import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  JOURS, VOITURE_KWH_KM, bilan, chauffeEau, conseiller, consommation, cout, hauteurHorizon, panManuel, panneaux, pansRetenus, productionPan, rentabilite,
  repartir, soleil, somme, surfacesParClasse,
} from "../simulateur.js";

const eco = JSON.parse(readFileSync(new URL("../economie.json", import.meta.url)));
const proche = (a, b, tol) => assert.ok(Math.abs(a - b) <= tol, `${a} ≠ ${b} (± ${tol})`);

// Climat fictif : soleil direct proportionnel à sa hauteur, trois types de jour
const latitude = 45.7, longitude = 5.9;
const cube = (f) => JOURS.map((_, m) => [0, 1, 2].map((t) => Array.from({ length: 24 }, (_, h) => f(m, t, h))));
const hauteur = (m, h) => Math.max(0, soleil(15 + m * 30, h + 0.5, latitude, longitude).sinH);
const territoire = {
  latitude, longitude, ratio_performance: 0.8,
  panneau: { long: 1.762, large: 1.134, wc: 450, pas_plat: 1.75, inclinaison_plat: 10 },
  climat: { albedo: 0.2, direct: cube((m, t, h) => 400 * t * hauteur(m, h)), diffus: cube((m, t, h) => 200 * hauteur(m, h)) },
};
const sud = { p: 30, a: 180, t: 0, n: 20, m: [70, 95, 135, 150, 155, 175, 190, 175, 145, 105, 70, 65], o: [5.9, 45.7], r: [[0, 0, 10], [1, 0, 10]] };
const est = { ...sud, a: 90 };

test("la production mensuelle est celle de l'outil, pertes déduites", () => {
  const p = productionPan(sud, territoire);
  p.forEach((types, m) => proche((somme(types.map(somme)) * JOURS[m]) / 3, sud.m[m] * 0.8, 1e-6));
});

test("un pan à l'est produit plus tôt qu'un pan au sud", () => {
  const centre = (pan) => { const h = productionPan(pan, territoire)[5][2]; return somme(h.map((v, i) => v * i)) / somme(h); };
  assert.ok(centre(est) < centre(sud) - 0.5);
  proche(centre(sud), 13.2, 0.6); // midi solaire vers 13 h 40 en heure d'été
});

test("le total de consommation est respecté pour tous les profils", () => {
  for (const presence of ["absent", "present", "activite"]) for (const eau of ["non", "nuit", "jour"]) for (const chauffage of [false, true]) {
    const c = consommation({ kwh: 6000, presence, eau, chauffage });
    proche(somme(c.map((h, m) => somme(h) * JOURS[m])), 6000, 1);
    assert.ok(c.flat().every((v) => v >= 0));
  }
});

test("chauffer l'eau en journée augmente l'autoconsommation", () => {
  const p = [productionPan(sud, territoire)];
  const auto = (eau) => bilan(p, [8], consommation({ kwh: 5000, presence: "absent", eau, chauffage: false }), 450).autoconsomme;
  assert.ok(auto("jour") > auto("nuit") * 1.2);
});

test("la voiture s'ajoute à la consommation et rend les panneaux plus rentables", () => {
  const foyer = { kwh: 4500, presence: "absent", eau: "non", chauffage: false };
  const p = [productionPan(sud, territoire)];
  const total = (c) => somme(c.map((h, m) => somme(h) * JOURS[m]));
  proche(total(consommation({ ...foyer, voiture: null })), 4500, 1);
  const gain = (voiture) => {
    const conso = consommation({ ...foyer, voiture });
    if (voiture) proche(total(conso), 4500 + voiture.km * VOITURE_KWH_KM, 1);
    return rentabilite(bilan(p, [8], conso, 450), 3.6, eco).gain;
  };
  const [sans, nuit, soir, jour] = [null, "nuit", "soir", "jour"].map((recharge) => gain(recharge && { km: 12000, recharge }));
  assert.ok(sans <= nuit && nuit < soir && soir < jour, String([sans, nuit, soir, jour]));
  const conseil = (voiture) => conseiller([sud], p, consommation({ ...foyer, voiture }), 450, eco);
  assert.ok(conseil({ km: 12000, recharge: "jour" }) > conseil(null));
});

test("le bilan reste cohérent", () => {
  const conso = consommation({ kwh: 4500, presence: "absent", eau: "non", chauffage: false });
  const r = bilan([productionPan(sud, territoire)], [10], conso, 450);
  proche(r.production, somme(sud.m) * 0.8 * 4.5, 1);
  assert.ok(r.autoconsomme > 0 && r.autoconsomme < Math.min(r.production, r.consommation));
});

test("les panneaux vont d'abord sur le meilleur pan", () => {
  assert.deepEqual(repartir([{ n: 5 }, { n: 3 }, { n: 0 }], 7), [5, 2, 0]);
});

test("coût : paliers exacts et interpolation", () => {
  for (const [x, y] of eco.cout_installation) proche(cout(x, eco.cout_installation), y, 1e-9);
  assert.ok(cout(200, eco.cout_installation) > cout(100, eco.cout_installation));
});

test("rentabilité : calcul à la main sans inflation ni usure", () => {
  const h = { ...eco, prix_kwh: 0.2, tarif_injection: 0.01, hausse_prix_annuelle: 0, perte_production_annuelle: 0,
    entretien_annuel_part: 0, onduleur_par_kwc: 0, duree_annees: 25, tarif_injection_annees: 20 };
  const r = rentabilite({ production: 4000, autoconsomme: 2000 }, 3, h, 4200);
  proche(r.gain, 25 * 400 + 20 * 20 - 4200, 1e-6);
  proche(r.retour, 10, 1e-6);
  assert.equal(r.cumuls.length, h.duree_annees + 1);
  assert.equal(r.cumuls[0], -4200);
  assert.equal(r.cumuls.at(-1), r.gain);
  assert.equal(rentabilite({ production: 100, autoconsomme: 10 }, 3, h, 4200).retour, null);
});

test("la taille conseillée est bien la plus rentable", () => {
  const p = [productionPan(sud, territoire)];
  const conso = consommation({ kwh: 4500, presence: "absent", eau: "non", chauffage: false });
  const gain = (n) => rentabilite(bilan(p, [n], conso, 450), n * 0.45, eco).gain;
  const n = conseiller([sud], p, conso, 450, eco);
  for (let k = 1; k <= 20; k++) assert.ok(gain(k) <= gain(n) + 1e-9);
});

test("chauffe-eau solaire : couverture plausible", () => {
  const r = chauffeEau(sud, 4, [2, 4, 8, 11, 15, 19, 21, 21, 17, 12, 6, 3]);
  assert.ok(r.couverture > 0.5 && r.couverture < 0.8, String(r.couverture));
  assert.ok(chauffeEau({ ...sud, m: sud.m.map((v) => v / 2) }, 4, new Array(12).fill(10)).couverture < r.couverture);
});

test("géométrie des panneaux : dimensions, sens et nombre", () => {
  const liste = panneaux(sud, 12, territoire.panneau);
  assert.equal(liste.length, 12);
  const m = ([a, b]) => Math.hypot((b[0] - a[0]) * 111320 * Math.cos(45.7 * Math.PI / 180), (b[1] - a[1]) * 111132);
  proche(m([liste[0][0], liste[0][1]]), 1.134, 0.005); // portrait : petit côté à l'horizontale
  proche(m([liste[0][1], liste[0][2]]), 1.762 * Math.cos(Math.PI / 6), 0.005); // grand côté raccourci par la pente
  assert.ok(liste[10][0][1] < liste[0][0][1]); // le rang suivant est plus bas sur un pan sud
});

test("un rang décalé garde ses panneaux jointifs", () => {
  const droit = panneaux({ ...sud, r: [[0, 0, 3], [1, 0, 3]] }, 6, territoire.panneau);
  const decale = panneaux({ ...sud, r: [[0, 0, 3], [1, -0.5, 3]] }, 6, territoire.panneau);
  assert.deepEqual(decale.slice(0, 3), droit.slice(0, 3));
  const ecart = (a, b) => (b[0][0] - a[0][0]) * 111320 * Math.cos(45.7 * Math.PI / 180);
  proche(Math.abs(ecart(droit[3], decale[3])), 0.577, 0.001); // un demi-panneau
  proche(ecart(decale[3], decale[4]), ecart(droit[3], droit[4]), 1e-6);
});

test("pan décrit à la main : le sud l'emporte, et l'horizontale rend le global", () => {
  const an = (pente, azimut) => somme(panManuel({ surface: 40, pente, azimut }, territoire).m);
  assert.ok(an(30, 180) > an(30, 90) && an(30, 90) > an(30, 0));
  const { direct, diffus } = territoire.climat;
  const milieu = [15, 45, 74, 105, 135, 162, 198, 228, 258, 288, 318, 344];
  // Hauteur moyenne du soleil pendant l'heure, minute par minute
  const sinus = (m, h) => somme(Array.from({ length: 60 }, (_, k) => Math.max(0, soleil(milieu[m], h + (k + 0.5) / 60, latitude, longitude).sinH))) / 60;
  const attendu = somme(JOURS.map((j, m) => (j / 3000) * somme([0, 1, 2].map((t) => somme(direct[m][t].map((d, h) =>
    d * sinus(m, h) + diffus[m][t][h]))))));
  proche(an(0, 180), attendu, attendu * 5e-4);
  const pan = panManuel({ surface: 40, pente: 30, azimut: 180 }, territoire);
  assert.equal(pan.n, 15);
  assert.deepEqual(panneaux(pan, 5, territoire.panneau), []);
});

// Horizon écrit comme par l'outil : `f` donne la hauteur en degrés selon l'azimut en degrés
const horizon = (f, n = 36) => String.fromCharCode(...Array.from({ length: n }, (_, k) => 35 + Math.round(f((360 * k) / n))));

test("l'horizon se relit dans toutes les directions", () => {
  const h = horizon((a) => (a === 90 ? 40 : a === 350 ? 20 : 0));
  const deg = (a) => (hauteurHorizon(h, (a * Math.PI) / 180) * 180) / Math.PI;
  proche(deg(90), 40, 1e-9);
  proche(deg(95), 20, 1e-9); // à mi-chemin entre deux directions
  proche(deg(355), 10, 1e-9); // la dernière direction rejoint la première
  proche(deg(-5), deg(355), 1e-9);
  proche(deg(180), 0, 1e-9);
  assert.equal(hauteurHorizon("", 1), 0);
  assert.equal(hauteurHorizon(undefined, 1), 0);
});

test("une ombre à l'ouest coupe la production du soir sans changer le total du mois", () => {
  const libre = productionPan(sud, territoire);
  const ombre = productionPan({ ...sud, h: horizon((a) => (a > 200 && a < 340 ? 50 : 0)) }, territoire);
  const jour = (p) => p[5][2]; // une journée claire de juin
  proche(somme(jour(ombre)), somme(jour(libre)), somme(jour(libre)) * 0.1);
  ombre.forEach((types, m) => proche((somme(types.map(somme)) * JOURS[m]) / 3, sud.m[m] * 0.8, 1e-6));
  assert.ok(jour(ombre)[18] < 0.5 * jour(libre)[18] && jour(ombre)[10] > jour(libre)[10]);
  // Moins de soleil le soir, quand on consomme : l'autoconsommation baisse
  const conso = consommation({ kwh: 4500, presence: "absent", eau: "non", chauffage: false });
  assert.ok(bilan([ombre], [7], conso, 450).autoconsomme < 0.97 * bilan([libre], [7], conso, 450).autoconsomme);
});

test("un horizon dégagé ne change rien, avec ou sans données d'horizon", () => {
  assert.deepEqual(productionPan({ ...sud, h: horizon(() => 0) }, territoire), productionPan(sud, territoire));
  const [avec, sans] = [horizon(() => 0, 60), ""].map((h) => panManuel({ surface: 40, pente: 30, azimut: 135, horizon: h }, territoire).m);
  avec.forEach((v, m) => proche(v, sans[m], sans[m] * 2e-3)); // le ciel est intégré par directions dans un cas, exact dans l'autre
});

test("pan décrit à la main : une montagne au sud pèse surtout l'hiver", () => {
  const montagne = horizon((a) => (a > 90 && a < 270 ? 25 : 0), 60); // le soleil de décembre monte à 21°
  const [libre, ombre] = ["", montagne].map((h) => panManuel({ surface: 40, pente: 30, azimut: 180, horizon: h }, territoire));
  // En décembre, il ne reste que la lumière du ciel
  const couvert = { ...territoire, climat: { ...territoire.climat, direct: cube(() => 0) } };
  const ciel = panManuel({ surface: 40, pente: 30, azimut: 180 }, couvert);
  assert.ok(ombre.m[11] < ciel.m[11] && ombre.m[11] > 0.7 * ciel.m[11], `${ombre.m[11]} ${ciel.m[11]}`);
  assert.ok(ombre.m[5] > 0.9 * libre.m[5] && ombre.m[5] < libre.m[5]);
  assert.equal(ombre.h, montagne); // la forme de la journée en tient compte aussi
});

test("les pans peu ensoleillés ne sont équipés que sur demande, et en dernier", () => {
  const pans = [{ n: 5 }, { n: 8, f: 1 }, { n: 0 }];
  assert.deepEqual(pansRetenus(pans, false).map((p) => p.n), [5, 0, 0]);
  assert.deepEqual(pansRetenus(pans, true).map((p) => p.n), [5, 8, 0]);
  assert.equal(pans[1].n, 8);
  assert.deepEqual(repartir(pansRetenus(pans, true), 7), [5, 2, 0]);
});

test("le bilan d'un territoire garde l'ordre des classes : la plus ensoleillée d'abord", () => {
  assert.deepEqual(surfacesParClasse([{ classes: [30, 20, 1] }, { classes: [10, 5, 2] }]), [40, 25, 3]);
});
