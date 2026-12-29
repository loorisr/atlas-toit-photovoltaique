// Modèle de simulation : fonctions pures, sans accès au DOM, testées par `node --test`.

export const JOURS = [31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
const MILIEU_MOIS = [15, 45, 74, 105, 135, 162, 198, 228, 258, 288, 318, 344];
// Heure légale française, approchée au mois près (changements fin mars et fin octobre)
const DECALAGE_HORAIRE = [1, 1, 1, 2, 2, 2, 2, 2, 2, 2, 1, 1];
// La consommation varie à l'échelle de la minute, le calcul est horaire : sans correction,
// l'autoconsommation serait surestimée.
export const SIMULTANEITE = 0.9;
// Voiture électrique : 18 kWh aux 100 km environ, plus 10 % de pertes de recharge
export const VOITURE_KWH_KM = 0.2;

const rad = Math.PI / 180;
export const somme = (t) => t.reduce((a, b) => a + b, 0);

/** Surfaces [très appropriée, appropriée, peu appropriée] d'un ensemble de communes, dans l'ordre de leurs `classes`. */
export const surfacesParClasse = (communes) => [0, 1, 2].map((k) => somme(communes.map((c) => c.classes[k])));

/** Azimut (radians depuis le nord) et sinus de la hauteur du soleil. Mêmes formules que l'outil. */
export function soleil(jour, heureUtc, lat, lon) {
  const g = (2 * Math.PI * (jour - 1 + (heureUtc - 12) / 24)) / 365;
  const decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g)
    + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
  const equation = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g)
    - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g));
  const angle = ((heureUtc * 60 + equation + 4 * lon) / 4 - 180) * rad;
  const phi = lat * rad;
  const sinH = Math.sin(phi) * Math.sin(decl) + Math.cos(phi) * Math.cos(decl) * Math.cos(angle);
  const est = -Math.cos(decl) * Math.sin(angle);
  const nord = Math.cos(phi) * Math.sin(decl) - Math.sin(phi) * Math.cos(decl) * Math.cos(angle);
  return { azimut: Math.atan2(est, nord), sinH };
}

/**
 * Hauteur de l'horizon (radians) vers un azimut (radians depuis le nord).
 * L'outil l'écrit en texte : un caractère par direction depuis le nord, un degré par niveau, « # » pour zéro.
 */
export function hauteurHorizon(horizon, azimut) {
  if (!horizon) return 0;
  const n = horizon.length;
  const tour = azimut / (2 * Math.PI);
  const f = (tour - Math.floor(tour)) * n;
  const k = Math.floor(f);
  const h = (i) => horizon.charCodeAt(i % n) - 35;
  return (h(k) * (1 - f + k) + h(k + 1) * (f - k)) * rad;
}

const POSITIONS = 4; // positions du soleil par heure : l'ombre arrive et repart en cours d'heure

/** Part du rayonnement direct reçue par un plan (angles en radians), ombre de l'horizon comprise : [mois][heure UTC]. */
function partDirecte(pente, azimut, horizon, { latitude, longitude }) {
  return JOURS.map((_, m) => Array.from({ length: 24 }, (_, h) => {
    let total = 0;
    for (let k = 0; k < POSITIONS; k++) {
      const s = soleil(MILIEU_MOIS[m], h + (k + 0.5) / POSITIONS, latitude, longitude);
      if (s.sinH <= 0 || Math.asin(s.sinH) <= hauteurHorizon(horizon, s.azimut)) continue;
      const cosI = Math.cos(pente) * s.sinH + Math.sin(pente) * Math.sqrt(1 - s.sinH ** 2) * Math.cos(s.azimut - azimut);
      total += Math.max(cosI, 0);
    }
    return total / POSITIONS;
  }));
}

/** Part du ciel vue par un plan (angles en radians) au-dessus de l'horizon. Même intégrale que l'outil. */
function partDuCiel(pente, azimut, horizon) {
  if (!horizon) return (1 + Math.cos(pente)) / 2;
  const n = horizon.length;
  let ciel = 0;
  for (let k = 0; k < n; k++) {
    const a = (2 * Math.PI * k) / n;
    const face = Math.sin(pente) * Math.cos(a - azimut);
    let h = hauteurHorizon(horizon, a);
    if (face < 0) h = Math.max(h, Math.atan2(-face, Math.cos(pente))); // le plan se cache lui-même le ciel derrière lui
    ciel += face * (Math.PI / 4 - h / 2 - Math.sin(2 * h) / 4) + (Math.cos(pente) * Math.cos(h) ** 2) / 2;
  }
  return (2 * ciel) / n;
}

/**
 * Production horaire d'un kWc posé sur un pan : [mois][type de jour][heure légale], en kWh.
 * La forme vient du climat, de l'orientation et de l'horizon du pan (`h`, absent des anciens calculs) ;
 * le total de chaque mois vient de l'outil, qui a suivi l'ombre point par point.
 */
export function productionPan(pan, territoire) {
  const { climat, ratio_performance: pr, panneau } = territoire;
  const pente = (pan.t === 2 ? panneau.inclinaison_plat : pan.p) * rad;
  const part = partDirecte(pente, pan.a * rad, pan.h, territoire);
  return JOURS.map((jours, m) => {
    const brut = climat.direct[m].map((directs, type) => {
      const heures = new Array(24).fill(0);
      directs.forEach((direct, h) => {
        const diffus = (climat.diffus[m][type][h] * (1 + Math.cos(pente))) / 2;
        heures[(h + DECALAGE_HORAIRE[m]) % 24] = direct * part[m][h] + diffus;
      });
      return heures;
    });
    const total = (somme(brut.map(somme)) * jours) / 3;
    const echelle = total > 0 ? (pan.m[m] * pr) / total : 0;
    return brut.map((heures) => heures.map((v) => v * echelle));
  });
}

/**
 * Pan décrit à la main, quand le toit n'a pas été calculé. Seule l'ombre des montagnes est connue (`horizon`) ;
 * celle des arbres et des voisins ne l'est pas. `surface` est celle du pan, dans le sens de la pente.
 */
export function panManuel({ surface, pente, azimut, horizon = "" }, territoire) {
  const { climat, panneau } = territoire;
  const p = pente * rad;
  const part = partDirecte(p, azimut * rad, horizon, territoire);
  const plat = partDirecte(0, 0, "", territoire); // rayonnement global au sol, dont une part est réfléchie
  const ciel = partDuCiel(p, azimut * rad, horizon);
  const m = JOURS.map((jours, mois) => {
    let total = 0;
    climat.direct[mois].forEach((directs, type) => directs.forEach((direct, h) => {
      const diffus = climat.diffus[mois][type][h];
      total += direct * part[mois][h] + diffus * ciel;
      total += ((direct * plat[mois][h] + diffus) * climat.albedo * (1 - Math.cos(p))) / 2;
    }));
    return (total * jours) / 3 / 1000;
  });
  // Les trois quarts de la surface : reculs, cheminées et fenêtres de toit
  const n = Math.floor((surface * 0.75) / (panneau.long * panneau.large));
  return { s: surface, p: pente, a: azimut, m, n, r: [], h: horizon, manuel: true };
}

// Répartition sur la journée (heure légale) ; normalisée à l'usage
const JOURNEES = {
  absent: [3, 2.5, 2.5, 2.5, 2.5, 3, 5, 6, 4.5, 3, 3, 3, 3.5, 3, 3, 3, 3.5, 5, 7.5, 9, 8.5, 7, 5.5, 4],
  present: [2.5, 2.3, 2.3, 2.3, 2.3, 2.5, 3.5, 4.5, 4.8, 4.5, 4.5, 5.5, 6.5, 5, 4, 4, 4.2, 5, 6.5, 7.5, 7, 6, 4.5, 3.3],
  activite: [1.2, 1.2, 1.2, 1.2, 1.2, 1.5, 3, 5.5, 8, 9, 9, 9, 7, 8.5, 9, 9, 8.5, 7, 4, 2.5, 1.5, 1.3, 1.2, 1.2],
  chauffage: [3.5, 3.5, 3.5, 3.5, 4, 5, 6, 5.5, 4.5, 4, 3.8, 3.6, 3.5, 3.3, 3.2, 3.3, 3.8, 4.8, 5.5, 5.5, 5.2, 4.8, 4.2, 3.8],
  eau_nuit: [18, 18, 14, 9, 5, 2, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 10, 20],
  eau_jour: [0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 8, 18, 22, 22, 16, 9, 3, 0, 0, 0, 0, 0, 0, 0],
  voiture_nuit: [16, 16, 16, 14, 10, 6, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 6, 14],
  voiture_soir: [2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 4, 16, 22, 22, 17, 11, 6],
  voiture_jour: [0, 0, 0, 0, 0, 0, 0, 0, 0, 4, 11, 16, 18, 18, 16, 11, 6, 0, 0, 0, 0, 0, 0, 0],
};
const MOIS_BASE = [1.14, 1.1, 1.03, 0.97, 0.93, 0.9, 0.9, 0.88, 0.95, 1, 1.07, 1.13];
const MOIS_CHAUFFAGE = [0.19, 0.16, 0.13, 0.08, 0.03, 0, 0, 0, 0.01, 0.07, 0.14, 0.19];
const MOIS_EAU = [1.12, 1.12, 1.08, 1.03, 0.98, 0.92, 0.87, 0.85, 0.92, 1, 1.05, 1.1];
const MOIS_VOITURE = [1.15, 1.12, 1.05, 0.98, 0.93, 0.9, 0.92, 0.92, 0.93, 0.98, 1.06, 1.13]; // le froid consomme

const normer = (t) => { const s = somme(t); return t.map((v) => v / s); };

/**
 * Consommation [mois][heure légale] en kWh, pour un total annuel `kwh`.
 * `voiture` ({ km, recharge: "nuit" | "soir" | "jour" }) s'ajoute à ce total.
 */
export function consommation({ kwh, presence, chauffage, eau, voiture = null }) {
  // Part de chaque usage : ordres de grandeur d'un logement français tout électrique
  const partEau = eau === "non" ? 0 : Math.min(2000 / Math.max(kwh, 1), chauffage ? 0.18 : 0.4);
  const partChauffage = chauffage ? 0.55 : 0;
  const partBase = 1 - partEau - partChauffage;
  const base = normer(JOURNEES[presence]);
  const chauf = normer(JOURNEES.chauffage);
  const cumulus = normer(JOURNEES[eau === "jour" ? "eau_jour" : "eau_nuit"]);
  const mBase = normer(MOIS_BASE.map((v, m) => v * JOURS[m]));
  const mEau = normer(MOIS_EAU.map((v, m) => v * JOURS[m]));
  const recharge = normer(JOURNEES[`voiture_${voiture?.recharge ?? "nuit"}`]);
  const mVoiture = normer(MOIS_VOITURE.map((v, m) => v * JOURS[m]));
  const kwhVoiture = voiture ? voiture.km * VOITURE_KWH_KM : 0;
  return JOURS.map((jours, m) => base.map((_, h) => (kwh * (
    partBase * mBase[m] * base[h] + partChauffage * MOIS_CHAUFFAGE[m] * chauf[h] + partEau * mEau[m] * cumulus[h]
  ) + kwhVoiture * mVoiture[m] * recharge[h]) / jours));
}

/** Pans à équiper. Ceux que l'outil juge trop peu ensoleillés (`f`) restent vides, sauf si on les accepte tous. */
export const pansRetenus = (pans, tous) => pans.map((pan) => (pan.f && !tous ? { ...pan, n: 0 } : pan));

/** Répartit `n` panneaux sur les pans, du plus ensoleillé au moins ensoleillé. */
export function repartir(pans, n) {
  let reste = n;
  return pans.map((pan) => {
    const pris = Math.min(reste, pan.n);
    reste -= pris;
    return pris;
  });
}

/** Bilan mensuel d'une installation de `repartition[i]` panneaux sur le pan i. */
export function bilan(productions, repartition, conso, wc) {
  const mois = JOURS.map((jours, m) => {
    let production = 0;
    let autoconsomme = 0;
    for (let type = 0; type < 3; type++) {
      for (let h = 0; h < 24; h++) {
        let p = 0;
        for (let i = 0; i < repartition.length; i++) {
          if (repartition[i]) p += productions[i][m][type][h] * repartition[i] * wc / 1000;
        }
        production += p;
        autoconsomme += Math.min(p, conso[m][h]) * SIMULTANEITE;
      }
    }
    return {
      production: (production * jours) / 3,
      autoconsomme: (autoconsomme * jours) / 3,
      consommation: somme(conso[m]) * jours,
    };
  });
  const total = (cle) => somme(mois.map((v) => v[cle]));
  return { mois, production: total("production"), autoconsomme: total("autoconsomme"), consommation: total("consommation") };
}

/** Coût posé TTC par interpolation linéaire des paliers. */
export function cout(kwc, paliers) {
  const n = paliers.length;
  let k = 1;
  while (k < n - 1 && kwc > paliers[k][0]) k++;
  const [[x0, y0], [x1, y1]] = [paliers[k - 1], paliers[k]];
  return y0 + ((kwc - x0) * (y1 - y0)) / (x1 - x0);
}

/** Flux financiers sur la durée de vie, en euros courants. */
export function rentabilite(resultat, kwc, eco, coutTotal = cout(kwc, eco.cout_installation)) {
  const injecte = resultat.production - resultat.autoconsomme;
  const investissement = coutTotal - eco.prime_par_kwc * kwc;
  const economie = resultat.autoconsomme * eco.prix_kwh;
  const vente = kwc <= eco.puissance_max_guichet_kwc ? injecte * eco.tarif_injection : 0;
  let cumul = -investissement;
  let retour = null;
  const cumuls = [cumul]; // bilan à la fin de chaque année
  for (let a = 1; a <= eco.duree_annees; a++) {
    const usure = (1 - eco.perte_production_annuelle) ** (a - 1);
    let flux = economie * usure * (1 + eco.hausse_prix_annuelle) ** (a - 1);
    if (a <= eco.tarif_injection_annees) flux += vente * usure;
    flux -= investissement * eco.entretien_annuel_part;
    if (a === eco.onduleur_annee) flux -= eco.onduleur_par_kwc * kwc;
    if (cumul < 0 && cumul + flux >= 0) retour = a - 1 + -cumul / flux;
    else if (cumul + flux < 0) retour = null;
    cumul += flux;
    cumuls.push(cumul);
  }
  return { cout: coutTotal, economie, vente, gain: cumul, retour, cumuls };
}

/** Nombre de panneaux qui maximise le gain sur la durée de vie (au moins 1). */
export function conseiller(pans, productions, conso, wc, eco) {
  const max = Math.min(somme(pans.map((p) => p.n)), Math.floor((eco.puissance_max_guichet_kwc * 1000) / wc));
  let mieux = { n: Math.min(1, max), gain: -Infinity };
  // Au-delà de 40 panneaux, un pas plus grand suffit
  for (let n = 1; n <= max; n += n < 40 ? 1 : 5) {
    const r = bilan(productions, repartir(pans, n), conso, wc);
    const { gain } = rentabilite(r, (n * wc) / 1000, eco);
    if (gain > mieux.gain) mieux = { n, gain };
  }
  return mieux.n;
}

/**
 * Chauffe-eau solaire individuel, méthode f-chart (Klein, Beckman, Duffie) pour l'eau chaude.
 * Capteurs plans vitrés courants : FR·UL = 4 W/m²K, FR·(τα) = 0,75.
 */
export function chauffeEau(pan, personnes, temperature) {
  const surface = Math.max(2, personnes);
  const eauFroide = [8, 8, 9, 11, 13, 15, 17, 17, 16, 14, 11, 9];
  const chaude = 55;
  const mois = JOURS.map((jours, m) => {
    const besoin = (personnes * 40 * 1.163 * (chaude - eauFroide[m]) * jours) / 1000; // kWh
    const ta = temperature[m];
    const x = (surface * 4 * (11.6 + 1.18 * chaude + 3.86 * eauFroide[m] - 2.32 * ta) * jours * 24) / 1000 / besoin;
    const y = (surface * 0.75 * 0.95 * pan.m[m]) / besoin;
    const f = 1.029 * y - 0.065 * x - 0.245 * y ** 2 + 0.0018 * x ** 2 + 0.0215 * y ** 3;
    // Le polynôme n'est valable que pour Y ≤ 3 : au-delà, la couverture est totale
    return { besoin, solaire: besoin * (y > 3 ? 1 : Math.min(1, Math.max(0, f))) };
  });
  const besoin = somme(mois.map((v) => v.besoin));
  const solaire = somme(mois.map((v) => v.solaire));
  return { surface, besoin, solaire, couverture: solaire / besoin };
}

/** Coins [lon, lat] de chaque panneau posé sur un pan (les `limite` premiers). */
export function panneaux(pan, limite, panneau) {
  if (!pan.n || !limite || !pan.o) return []; // un pan décrit à la main n'a pas d'emplacement
  const a = pan.a * rad;
  const c = pan.t === 2 ? 1 : Math.cos(pan.p * rad);
  const jeu = 0.02;
  const portrait = pan.t === 0;
  const lu = portrait ? panneau.large : panneau.long;
  const lv = pan.t === 2 ? panneau.large * Math.cos(panneau.inclinaison_plat * rad) : portrait ? panneau.long : panneau.large;
  const pas = pan.t === 2 ? panneau.pas_plat : lv + jeu;
  const parLat = 1 / 111132;
  const parLon = 1 / (111320 * Math.cos(pan.o[1] * rad));
  const point = (u, v) => {
    const x = u * Math.cos(a) + v * c * Math.sin(a);
    const y = -u * Math.sin(a) + v * c * Math.cos(a);
    return [pan.o[0] + x * parLon, pan.o[1] + y * parLat];
  };
  const sortie = [];
  for (const [rang, debut, nombre] of pan.r) {
    for (let q = 0; q < nombre; q++) {
      if (sortie.length >= limite) return sortie;
      const u = (debut + q) * (lu + jeu);
      const v = rang * pas;
      sortie.push([point(u, v), point(u + lu, v), point(u + lu, v + lv), point(u, v + lv), point(u, v)]);
    }
  }
  return sortie;
}
