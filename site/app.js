import * as maplibre from "./vendor/maplibre-gl.mjs";
import {
  bilan, chauffeEau, conseiller, consommation, panManuel, panneaux, productionPan, rentabilite, repartir, somme,
} from "./simulateur.js";

const $ = (s) => document.querySelector(s);
// L'espace fine insécable de Intl manque dans la police des titres : on prend l'espace insécable
const nombre = (v, d = 0) => new Intl.NumberFormat("fr-FR", { maximumFractionDigits: d, minimumFractionDigits: d })
  .format(v).replaceAll("\u202f", "\u00a0");
const euros = (v) => `${nombre(Math.round(v))}\u00a0€`;
const arrondi = (v, pas) => Math.round(v / pas) * pas;
const MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
const GEOCODAGE = "https://data.geopf.fr/geocodage";
const ZOOM_DETAIL = 16;

async function lire(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} : ${r.status}`);
  return r.json();
}

let territoire;
let eco;
let carte;
let toit = null; // toit sélectionné et tout ce qui en découle

// ---------------------------------------------------------------- Démarrage

async function demarrer() {
  try {
    [territoire, eco] = await Promise.all([lire("data/territoire.json"), lire("economie.json")]);
  } catch (e) {
    $("#territoire").textContent = "Données absentes";
    $("#message").textContent = "Les fichiers du dossier data/ manquent. Lancez l’outil de calcul pour les produire.";
    throw e;
  }
  document.title = `Cadastre solaire – ${territoire.nom}`;
  $("#territoire").textContent = territoire.nom;
  afficherTerritoire();
  creerCarte();
  brancherRecherche();
  brancherSimulateur();
}

function afficherTerritoire() {
  const c = territoire.communes;
  const total = (cle) => somme(c.map((v) => v[cle]));
  chiffres("#bilan", [
    [nombre(total("batiments")), "", "bâtiments analysés"],
    [nombre(total("kwc") / 1000), "MWc", "installables sur les toits bien exposés"],
    [nombre(total("mwh") / 1000), "GWh", "de production possible par an"],
  ]);
  $("#communes tbody").innerHTML = c.map((v) => `<tr><td>${v.nom}</td><td>${nombre(v.batiments)}</td>
    <td>${nombre(v.kwc / 1000, 1)}</td><td>${nombre(v.mwh / 1000, 1)}</td></tr>`).join("");
  const date = new Date(territoire.date).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  $("#mise-a-jour").textContent = `Calcul du ${date}. Hypothèses économiques : ${eco.date}.`;

  const { teintes, bornes } = territoire.couleurs;
  $("#degrade").style.background = `linear-gradient(90deg, ${teintes.join(",")})`;
  $("#echelle-min").textContent = "Peu de soleil";
  $("#echelle-max").textContent = "Beaucoup";
  $("#echelle").title = `De ${nombre(bornes[0])} à ${nombre(bornes.at(-1))} kWh/m² par an`;

  const { panneau, climat, ratio_performance: pr } = territoire;
  $("[data-annees]").textContent = `de ${climat.annees[0]} à ${climat.annees[1]}`;
  $("[data-panneau]").textContent = `${panneau.wc} Wc (${nombre(panneau.long, 2)} × ${nombre(panneau.large, 2)} m)`;
  $("[data-pertes]").textContent = `${nombre((1 - pr) * 100)} %`;
  $("[data-eco]").textContent = `Hypothèses de ${eco.date}, sur ${eco.duree_annees} ans. Électricité achetée : ${nombre(eco.prix_kwh * 100, 1)} c€/kWh `
    + `(${eco.prix_kwh_source}), en hausse de ${nombre(eco.hausse_prix_annuelle * 100)} % par an. Surplus vendu : ${nombre(eco.tarif_injection * 100, 1)} c€/kWh pendant `
    + `${eco.tarif_injection_annees} ans (${eco.tarif_injection_source}). Les panneaux perdent ${nombre(eco.perte_production_annuelle * 100, 1)} % par an ; `
    + `l’entretien coûte ${nombre(eco.entretien_annuel_part * 100, 1)} % de l’investissement par an et l’onduleur est remplacé la ${eco.onduleur_annee}e année. `
    + `Coût posé : ${eco.cout_installation_source.toLowerCase()}. Ni emprunt ni impôt ne sont comptés.`;
}

function chiffres(cible, liste) {
  $(cible).innerHTML = liste.map(([v, u, l]) => `<div><dt>${l}</dt><dd>${v}${u ? ` <small>${u}</small>` : ""}</dd></div>`).join("");
}

// ---------------------------------------------------------------- Carte

function wmts(couche, format) {
  return "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&STYLE=normal&TILEMATRIXSET=PM"
    + `&LAYER=${couche}&FORMAT=${format}&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}`;
}

function creerCarte() {
  maplibre.addProtocol("pmtiles", new pmtiles.Protocol().tile);
  const donnees = (nom) => `pmtiles://${new URL(`data/${nom}.pmtiles`, location.href).href}`;
  const vide = { type: "FeatureCollection", features: [] };
  const [o, s, e, n] = territoire.bornes;
  const polygones = territoire.contour.type === "Polygon" ? [territoire.contour.coordinates] : territoire.contour.coordinates;
  const monde = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]];
  const source = "© <a href='https://geoservices.ign.fr/'>IGN</a>, <a href='https://www.cmsaf.eu/'>EUMETSAT</a>";

  carte = new maplibre.Map({
    container: "carte",
    hash: "carte",
    bounds: territoire.bornes,
    fitBoundsOptions: { padding: 24 },
    maxBounds: [[o - 0.6, s - 0.4], [e + 0.6, n + 0.4]],
    maxZoom: 21,
    pitchWithRotate: false,
    canvasContextAttributes: { preserveDrawingBuffer: true, antialias: true },
    attributionControl: { compact: true },
    locale: {
      "NavigationControl.ZoomIn": "Zoomer", "NavigationControl.ZoomOut": "Dézoomer",
      "GeolocateControl.FindMyLocation": "Me localiser",
      "GeolocateControl.LocationNotAvailable": "Position indisponible",
      "AttributionControl.ToggleAttribution": "Afficher les sources",
    },
    style: {
      version: 8,
      sources: {
        photo: { type: "raster", tiles: [wmts("HR.ORTHOIMAGERY.ORTHOPHOTOS", "image/jpeg")], tileSize: 256, maxzoom: 19, attribution: source },
        plan: { type: "raster", tiles: [wmts("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png")], tileSize: 256, maxzoom: 19, attribution: source },
        potentiel: { type: "raster", url: donnees("potentiel"), tileSize: 512 },
        batiments: { type: "vector", url: donnees("batiments") },
        panneaux: { type: "geojson", data: vide },
        hors: {
          type: "geojson",
          data: { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [monde, ...polygones.map((p) => p[0])] } },
        },
      },
      layers: [
        { id: "photo", type: "raster", source: "photo" },
        { id: "plan", type: "raster", source: "plan", layout: { visibility: "none" } },
        { id: "hors", type: "fill", source: "hors", paint: { "fill-color": "#ffffff", "fill-opacity": 0.45 } },
        { id: "limite", type: "line", source: "hors", paint: { "line-color": "#2b1f56", "line-width": 2 } },
        {
          id: "potentiel", type: "raster", source: "potentiel", minzoom: 14.5,
          paint: { "raster-opacity": ["interpolate", ["linear"], ["zoom"], 14.5, 0, 15, 0.88], "raster-fade-duration": 0 },
        },
        {
          id: "batiments", type: "fill", source: "batiments", "source-layer": "batiments",
          paint: {
            "fill-color": ["match", ["get", "c"], 2, "#f6ad28", 1, "#db6a40", 0, "#6d3376", "#9a97a8"],
            "fill-opacity": ["interpolate", ["linear"], ["zoom"], 14.5, 0.9, 15, 0],
          },
        },
        {
          id: "contours", type: "line", source: "batiments", "source-layer": "batiments", minzoom: ZOOM_DETAIL,
          paint: {
            "line-color": "#ffffff",
            "line-width": ["case", ["boolean", ["feature-state", "choisi"], false], 3.5, ["boolean", ["feature-state", "survol"], false], 2, 0],
          },
        },
        { id: "panneaux", type: "fill", source: "panneaux", paint: { "fill-color": "#14213d", "fill-opacity": 0.92 } },
        { id: "cadres", type: "line", source: "panneaux", paint: { "line-color": "#c9d6ea", "line-width": ["interpolate", ["linear"], ["zoom"], 17, 0.4, 20, 1.5] } },
      ],
    },
  });
  window.carteSolaire = carte; // accès depuis la console et les tests
  carte.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-right");
  carte.addControl(new maplibre.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }), "top-right");
  carte.touchZoomRotate.disableRotation();

  const inviter = () => { $("#invite").hidden = carte.getZoom() >= ZOOM_DETAIL; };
  carte.on("zoom", inviter);
  inviter();

  let survol = null;
  const survoler = (id) => {
    if (id === survol) return;
    for (const [cle, etat] of [[survol, false], [id, true]]) {
      if (cle !== null) carte.setFeatureState({ source: "batiments", sourceLayer: "batiments", id: cle }, { survol: etat });
    }
    survol = id;
  };
  carte.on("mousemove", "batiments", (ev) => {
    carte.getCanvas().style.cursor = "pointer";
    survoler(ev.features[0].id);
  });
  carte.on("mouseleave", "batiments", () => { carte.getCanvas().style.cursor = ""; survoler(null); });
  carte.on("click", (ev) => {
    const proche = batimentProche(ev.point, 4);
    if (carte.getZoom() < ZOOM_DETAIL) {
      if (proche) allerA(milieu(proche), 18.5, 40);
      else carte.easeTo({ center: ev.lngLat, zoom: carte.getZoom() + 2 });
    } else if (proche) choisir(proche);
  });

  document.querySelectorAll("[data-fond]").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("[data-fond]").forEach((a) => a.setAttribute("aria-pressed", a === b));
    for (const f of ["photo", "plan"]) carte.setLayoutProperty(f, "visibility", f === b.dataset.fond ? "visible" : "none");
  }));
  $("#soleil").addEventListener("click", (ev) => {
    const actif = ev.currentTarget.getAttribute("aria-pressed") !== "true";
    ev.currentTarget.setAttribute("aria-pressed", actif);
    carte.setLayoutProperty("potentiel", "visibility", actif ? "visible" : "none");
    $("#echelle").hidden = !actif;
  });

  const partage = new URLSearchParams(location.hash.slice(1)).get("toit");
  if (partage) {
    const [id, n] = partage.split(",").map(Number);
    carte.once("idle", () => {
      const f = carte.querySourceFeatures("batiments", { sourceLayer: "batiments" }).find((b) => b.id === id);
      if (f) choisir(f, n);
    });
  }
}

/** Bâtiment sous un point de l'écran, ou le plus proche dans un rayon croissant. */
function batimentProche(point, rayonMax) {
  for (let r = 0; r <= rayonMax; r += 4) {
    const cadre = [[point.x - r, point.y - r], [point.x + r, point.y + r]];
    const trouves = carte.queryRenderedFeatures(cadre, { layers: ["batiments"] });
    if (trouves.length) return trouves[0];
  }
  return null;
}

/** Va à un point et ouvre le toit qui s'y trouve (ou le plus proche, dans `marge` pixels). */
function allerA(lngLat, zoom, marge = 4) {
  return new Promise((fini) => {
    carte.once("moveend", () => carte.once("idle", () => {
      const f = batimentProche(carte.project(lngLat), marge);
      if (f) choisir(f);
      fini(Boolean(f));
    }));
    carte.flyTo({ center: lngLat, zoom, duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 1600 });
    carte.triggerRepaint();
  });
}

// ---------------------------------------------------------------- Recherche d'adresse

function brancherRecherche() {
  const champ = $("#adresse");
  const liste = $("#propositions");
  const codes = new Set(territoire.communes.map((c) => c.code));
  let resultats = [];
  let actif = -1;
  let attente;
  let numero = 0;

  const fermer = () => { liste.hidden = true; champ.setAttribute("aria-expanded", "false"); champ.removeAttribute("aria-activedescendant"); actif = -1; };
  const surligner = (k) => {
    actif = k;
    [...liste.children].forEach((li, i) => li.setAttribute("aria-selected", i === k));
    if (k >= 0) champ.setAttribute("aria-activedescendant", `proposition-${k}`);
  };

  async function chercher() {
    const texte = champ.value.trim();
    const moi = ++numero;
    if (texte.length < 3) { resultats = []; fermer(); return; }
    const p = new URLSearchParams({ q: texte, limit: 15, autocomplete: 1, index: "address", lat: territoire.latitude, lon: territoire.longitude });
    const r = await lire(`${GEOCODAGE}/search?${p}`);
    if (moi !== numero) return;
    resultats = r.features.filter((f) => codes.has(f.properties.citycode)).slice(0, 6);
    liste.replaceChildren(...resultats.map((f, i) => {
      const li = document.createElement("li");
      li.id = `proposition-${i}`;
      li.setAttribute("role", "option");
      li.textContent = f.properties.label;
      li.addEventListener("mousedown", (ev) => { ev.preventDefault(); aller(f); });
      return li;
    }));
    liste.hidden = !resultats.length;
    champ.setAttribute("aria-expanded", String(resultats.length > 0));
    surligner(-1);
    $("#message").textContent = resultats.length ? "" : `Aucune adresse trouvée sur le territoire ${territoire.nom}.`;
  }
  const chercherSansEchec = () => chercher().catch(() => {
    $("#message").textContent = "La recherche d’adresse ne répond pas. Vous pouvez naviguer directement sur la carte.";
  });

  async function aller(f) {
    clearTimeout(attente);
    numero++;
    champ.value = f.properties.label;
    fermer();
    champ.blur();
    $("#message").textContent = "";
    const precis = f.properties.type === "housenumber";
    const [lng, lat] = f.geometry.coordinates;
    if (!precis) {
      const zoom = { street: 17.5, locality: 17 }[f.properties.type] ?? 14.5;
      carte.flyTo({ center: [lng, lat], zoom });
      $("#message").textContent = "Cliquez sur votre toit sur la carte.";
      return;
    }
    // À ce zoom, 100 pixels font environ 30 m : le point d'adresse est souvent au portail
    if (!await allerA({ lng, lat }, 18.5, 100)) $("#message").textContent = "Pas de toit repéré à cette adresse. Cliquez sur le bon bâtiment.";
  }

  champ.addEventListener("input", () => { clearTimeout(attente); attente = setTimeout(chercherSansEchec, 250); });
  champ.addEventListener("blur", fermer);
  champ.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") fermer();
    if ((ev.key === "ArrowDown" || ev.key === "ArrowUp") && resultats.length) {
      ev.preventDefault();
      liste.hidden = false;
      surligner((actif + (ev.key === "ArrowDown" ? 1 : -1) + resultats.length) % resultats.length);
    }
  });
  $("#recherche").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearTimeout(attente);
    if (actif < 0) await chercherSansEchec();
    const f = resultats[Math.max(actif, 0)];
    if (f) aller(f);
  });
}

// ---------------------------------------------------------------- Toit choisi

const ACTIVITES = new Set(["Commercial et services", "Industriel", "Agricole", "Sportif"]);
const ORIENTATIONS = ["Nord", "Nord-est", "Est", "Sud-est", "Sud", "Sud-ouest", "Ouest", "Nord-ouest"];
const orientation = (a) => ORIENTATIONS[Math.round(a / 45) % 8];

/** Milieu de l'emprise d'un bâtiment (ou du morceau présent dans la tuile). */
function milieu(f) {
  const xy = f.geometry.coordinates.flat(f.geometry.type === "Polygon" ? 1 : 2);
  const [lons, lats] = [0, 1].map((k) => xy.map((c) => c[k]));
  return { lng: (Math.min(...lons) + Math.max(...lons)) / 2, lat: (Math.min(...lats) + Math.max(...lats)) / 2 };
}

function marquer(id, choisi) {
  carte.setFeatureState({ source: "batiments", sourceLayer: "batiments", id }, { choisi });
}

const PAS_DE_RESULTAT = {
  recent: "Ce bâtiment est plus récent que le relevé laser : son toit n’a pas pu être mesuré.",
  illisible: "Le relevé laser ne permet pas de reconnaître la forme de ce toit, souvent parce qu’il est petit ou caché par des arbres.",
};

function choisir(f, nombreVoulu) {
  if (toit) marquer(toit.id, false);
  const p = f.properties;
  const lieu = milieu(f);
  toit = { id: f.id, lieu, surface: p.s, classes: JSON.parse(p.cl), usage: p.u, motif: p.motif, coutSaisi: null };
  marquer(f.id, true);

  $("#titre").textContent = `Toit de ${nombre(toit.surface)} m²`;
  const demande = f.id;
  lire(`${GEOCODAGE}/reverse?lon=${lieu.lng}&lat=${lieu.lat}&index=address&limit=1`).then((r) => {
    const a = r.features[0]?.properties;
    if (a && a.distance < 60 && toit?.id === demande) $("#titre").textContent = a.name;
  }).catch(() => {}); // sans adresse, la surface suffit comme titre

  const pro = ACTIVITES.has(toit.usage);
  document.querySelector(`[name=presence][value=${pro ? "activite" : "absent"}]`).checked = true;
  $("#kwh").value = pro ? Math.max(5000, arrondi(toit.surface * 40, 1000)) : 4500;
  $("#prix").value = eco.prix_kwh;

  $("#accueil").hidden = true;
  $("#resultat").hidden = false;
  document.body.classList.add("toit");
  carte.resize();
  const manuel = Boolean(toit.motif);
  $("#manuel").hidden = !manuel;
  $("#classes").hidden = manuel;
  if (manuel) {
    $("#verdict").textContent = `${PAS_DE_RESULTAT[toit.motif]} Vous pouvez le décrire vous-même.`;
    $("#m-surface").value = Math.max(5, Math.round(toit.surface / 2));
    simulerManuel(nombreVoulu);
  } else {
    afficherClasses(p.n);
    equiper(JSON.parse(p.pans), nombreVoulu);
  }
  $("#volet").scrollTop = 0;
}

function afficherClasses(max) {
  const [tres, bien, peu] = toit.classes;
  const total = Math.max(tres + bien + peu, 1);
  $("#verdict").textContent = max === 0 ? "Ce toit se prête mal au solaire : trop petit, trop découpé ou trop à l’ombre pour y poser des panneaux."
    : tres >= 15 ? `Ce toit se prête bien au solaire : ${nombre(tres)} m² reçoivent beaucoup de soleil.`
      : "Ce toit peut accueillir des panneaux, avec un ensoleillement moyen.";
  const parts = [["tres", "Très approprié", tres], ["bien", "Approprié", bien], ["peu", "Peu approprié", peu]];
  $("#classes").innerHTML = `<div class="barre" aria-hidden="true">${parts.filter((x) => x[2] > 0).map(([c, , v]) => `<span class="${c}" style="flex:${v / total}"></span>`).join("")}</div>
    <ul class="cles">${parts.map(([c, l, v]) => `<li><i class="${c}"></i>${l} : ${nombre(v)} m²</li>`).join("")}</ul>`;
}

function simulerManuel(nombreVoulu) {
  const pan = panManuel({
    surface: Math.min(Math.max(Number($("#m-surface").value) || 0, 0), 5000),
    azimut: Number($("#m-azimut").value),
    pente: Number($("#m-pente").value),
  }, territoire);
  equiper([pan], nombreVoulu);
}

/** Adopte une liste de pans et lance la simulation. */
function equiper(pans, nombreVoulu) {
  toit.pans = pans;
  toit.max = somme(pans.map((pan) => pan.n));
  toit.productions = pans.map((pan) => (pan.n ? productionPan(pan, territoire) : null));
  $("#simulateur").hidden = toit.max === 0;
  if (toit.max) {
    $("#nombre").max = toit.max;
    conseilEtSimuler(nombreVoulu);
  } else {
    dessinerPanneaux([]);
    adresseDuToit(0);
  }
}

function quitter() {
  if (toit) marquer(toit.id, false);
  toit = null;
  dessinerPanneaux([]);
  $("#resultat").hidden = true;
  $("#accueil").hidden = false;
  document.body.classList.remove("toit");
  carte.resize();
  const p = new URLSearchParams(location.hash.slice(1));
  p.delete("toit");
  history.replaceState(null, "", `#${decodeURIComponent(p)}`);
}

function dessinerPanneaux(repartition) {
  const features = repartition.flatMap((n, i) => panneaux(toit.pans[i], n, territoire.panneau))
    .map((c) => ({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [c] } }));
  carte.getSource("panneaux").setData({ type: "FeatureCollection", features });
}

function adresseDuToit(n) {
  const p = new URLSearchParams(location.hash.slice(1));
  p.set("toit", `${toit.id},${n}`);
  history.replaceState(null, "", `#${decodeURIComponent(p)}`);
}

// ---------------------------------------------------------------- Simulation

function brancherSimulateur() {
  $("#retour").addEventListener("click", quitter);
  $("#nombre").addEventListener("input", () => { toit.coutSaisi = null; simuler(); });
  $("#cout").addEventListener("input", (ev) => { toit.coutSaisi = ev.target.value === "" ? null : Math.max(0, Number(ev.target.value)); simuler(); });
  for (const s of ["#kwh", "#eau", "#chauffage", "#presence", "#prix"]) $(s).addEventListener("input", () => conseilEtSimuler(Number($("#nombre").value)));
  $("#personnes").addEventListener("input", thermique);
  $("#manuel").addEventListener("input", () => simulerManuel());
  $("#manuel").addEventListener("submit", (ev) => ev.preventDefault());
  $("#conseil").addEventListener("click", (ev) => {
    if (ev.target.closest("button")) { $("#nombre").value = toit.conseil; toit.coutSaisi = null; simuler(); }
  });
  $("#ouvrir-methode").addEventListener("click", () => $("#methode").showModal());
  $("#partager").addEventListener("click", async (ev) => {
    const bouton = ev.currentTarget;
    // Le lien vise le toit, même si la carte a été déplacée depuis
    const { lng, lat } = toit.lieu;
    const p = new URLSearchParams(location.hash.slice(1));
    p.set("carte", `19/${lat.toFixed(6)}/${lng.toFixed(6)}`);
    history.replaceState(null, "", `#${decodeURIComponent(p)}`);
    try {
      await navigator.clipboard.writeText(location.href);
      bouton.textContent = "Lien copié";
    } catch {
      bouton.textContent = "Copiez l’adresse de la page";
    }
    setTimeout(() => { bouton.textContent = "Copier le lien"; }, 2500);
  });
  $("#imprimer").addEventListener("click", () => {
    carte.once("render", async () => {
      $("#capture").src = carte.getCanvas().toDataURL("image/jpeg", 0.9);
      await $("#capture").decode();
      window.print();
    });
    carte.triggerRepaint();
  });
}

function lireSaisie() {
  return {
    kwh: Math.max(Number($("#kwh").value) || 0, 100),
    presence: document.querySelector("[name=presence]:checked").value,
    chauffage: $("#chauffage").checked,
    eau: $("#eau").value,
  };
}

const hypotheses = () => ({ ...eco, prix_kwh: Math.max(Number($("#prix").value) || 0, 0) });

/** Recalcule la taille conseillée ; `n` conserve le choix en cours s'il est donné. */
function conseilEtSimuler(n) {
  toit.conso = consommation(lireSaisie());
  toit.conseil = conseiller(toit.pans, toit.productions, toit.conso, territoire.panneau.wc, hypotheses());
  $("#nombre").value = n || toit.conseil;
  simuler();
  thermique();
}

function simuler() {
  const n = Number($("#nombre").value);
  const { wc } = territoire.panneau;
  const kwc = (n * wc) / 1000;
  const repartition = repartir(toit.pans, n);
  const r = bilan(toit.productions, repartition, toit.conso, wc);
  const h = hypotheses();
  const e = rentabilite(r, kwc, h, toit.coutSaisi ?? undefined);

  dessinerPanneaux(repartition);
  adresseDuToit(n);

  const puissance = `${nombre(kwc, 1)} kWc`;
  $("#nombre-valeur").textContent = `${nombre(n)} (${puissance})`;
  $("#nombre").setAttribute("aria-valuetext", `${n} panneaux, ${puissance}`);
  $("#conseil").innerHTML = `Ce toit peut en porter ${nombre(toit.max)}. `
    + (n === toit.conseil
      ? e.gain >= 0 ? "Cette taille est la plus rentable pour votre consommation."
        : "Avec ces hypothèses, aucune taille ne se rembourse : celle-ci est la moins coûteuse."
      : `<button type="button" class="lien">Revenir à la taille la plus rentable : ${nombre(toit.conseil)}</button>`);
  $("#pans tbody").innerHTML = toit.pans.map((p, i) => `<tr class="${repartition[i] ? "" : "inutilise"}">
    <td>${p.p < 6 ? "Plat" : orientation(p.a)}</td><td>${p.p}°</td><td>${nombre(p.s)} m²</td><td>${nombre(somme(p.m))}</td>
    <td>${repartition[i]} sur ${p.n}</td></tr>`).join("");

  chiffres("#chiffres", [
    [nombre(arrondi(r.production, 10)), "kWh", "produits par an"],
    [`${nombre((100 * r.autoconsomme) / r.production)} %`, "", "de la production utilisée sur place"],
    [`${nombre((100 * r.autoconsomme) / r.consommation)} %`, "", "de votre consommation couverte"],
    [nombre(r.production / kwc), "kWh/kWc", "de rendement du site"],
  ]);
  graphique(r.mois);

  chiffres("#budget", [
    [euros(arrondi(e.cout, 100)), "", "de coût estimé, pose comprise"],
    [euros(arrondi(e.economie + e.vente, 10)), "", "gagnés la première année"],
    [e.retour === null ? `Plus de ${h.duree_annees}` : nombre(Math.ceil(e.retour)), "ans", "pour rembourser l’installation"],
    [`${e.gain >= 0 ? "+" : "−"}${euros(arrondi(Math.abs(e.gain), 100))}`, "", `de bilan au bout de ${h.duree_annees} ans`],
  ]);
  if (document.activeElement !== $("#cout")) $("#cout").value = arrondi(e.cout, 100);
  const vendu = r.production - r.autoconsomme;
  $("#lecture").textContent = kwc > h.puissance_max_guichet_kwc
    ? `Au-delà de ${h.puissance_max_guichet_kwc} kWc, le tarif d’achat garanti ne s’applique plus : le surplus est compté à zéro ici. Une étude dédiée est nécessaire.`
    : `Utiliser 1 kWh sur place évite ${nombre(h.prix_kwh * 100, 1)} c€ d’achat ; le vendre rapporte ${nombre(h.tarif_injection * 100, 1)} c€. `
      + `Les ${nombre(arrondi(vendu, 10))} kWh injectés ne rapportent que ${euros(e.vente)} par an : mieux vaut consommer en journée que surdimensionner.`;
  $("#sources-eco").textContent = `${h.cout_installation_source}. ${h.prix_kwh_source}.`;
}

function thermique() {
  // Le chauffe-eau se pose sur le meilleur pan incliné
  const pan = toit.pans.filter((p) => p.t !== 2 && p.s >= 6).sort((a, b) => somme(b.m) - somme(a.m))[0];
  const personnes = Math.min(Math.max(Math.round(Number($("#personnes").value)) || 1, 1), 12);
  if (!pan) { $("#thermique").textContent = "Aucun pan incliné ne convient ici ; sur un toit plat, un châssis incliné est possible."; return; }
  const r = chauffeEau(pan, personnes, territoire.climat.temperature);
  $("#thermique").textContent = `Avec ${nombre(r.surface)} m² de capteurs sur le pan orienté ${orientation(pan.a).toLowerCase()}, `
    + `le soleil couvrirait environ ${nombre(r.couverture * 100)} % des besoins d’eau chaude, soit ${nombre(arrondi(r.solaire, 10))} kWh par an.`;
}

// ---------------------------------------------------------------- Graphique

const SERIES = [["auto", "Utilisé sur place", "var(--serie-1)"], ["injecte", "Injecté sur le réseau", "var(--serie-2)"]];

function graduation(max) {
  const brut = max / 4;
  const p = 10 ** Math.floor(Math.log10(brut));
  return [1, 2, 2.5, 5, 10].map((k) => k * p).find((v) => v >= brut);
}

function graphique(mois) {
  const L = 380, H = 190, gauche = 44, bas = 22;
  const pas = graduation(Math.max(...mois.map((m) => Math.max(m.production, m.consommation))));
  const haut = pas * Math.ceil(Math.max(...mois.map((m) => Math.max(m.production, m.consommation))) / pas);
  const y = (v) => 6 + (H - bas - 6) * (1 - v / haut);
  const bande = (L - gauche) / 12;
  const large = Math.min(bande - 8, 24);
  // Extrémité arrondie côté donnée, carrée côté base
  const colonne = (classe, x, v0, v1, arrondie) => {
    const [y0, y1] = [y(v0), y(v1)];
    const h = y0 - y1;
    if (h < 0.5) return "";
    const r = arrondie ? Math.min(4, h) : 0;
    return `<path class="${classe}" d="M${x} ${y0}V${y1 + r}q0 ${-r} ${r} ${-r}h${large - 2 * r}q${r} 0 ${r} ${r}V${y0}z"/>`;
  };
  const lignes = [];
  for (let v = 0; v <= haut + 1e-6; v += pas) {
    lignes.push(`<line class="grille" x1="${gauche}" x2="${L}" y1="${y(v)}" y2="${y(v)}"/><text x="${gauche - 6}" y="${y(v) + 4}" text-anchor="end">${nombre(v)}</text>`);
  }
  const valeurs = mois.map((m) => ({ ...m, injecte: m.production - m.autoconsomme }));
  const groupes = valeurs.map((m, i) => {
    const x0 = gauche + i * bande;
    const x = x0 + (bande - large) / 2;
    const ecart = haut * (2 / (H - bas - 6)); // 2 px de fond entre les deux segments
    const deux = m.injecte > ecart * 1.5;
    return `<g class="mois" tabindex="0" data-mois="${i}" aria-label="${MOIS[i]} : ${nombre(m.autoconsomme)} kWh utilisés sur place, ${nombre(m.injecte)} injectés, ${nombre(m.consommation)} consommés">
      <rect class="cible" x="${x0}" y="0" width="${bande}" height="${H - bas}"/>
      ${colonne("auto", x, 0, m.autoconsomme, !deux)}${deux ? colonne("injecte", x, m.autoconsomme + ecart, m.production, true) : ""}
      <line class="conso" x1="${x0 + 1}" x2="${x0 + bande - 1}" y1="${y(m.consommation)}" y2="${y(m.consommation)}"/>
      <text x="${x0 + bande / 2}" y="${H - 6}" text-anchor="middle">${MOIS[i][0].toUpperCase()}</text></g>`;
  });
  $("#legende").innerHTML = `<ul class="cles">${SERIES.map(([, l, c]) => `<li><i style="background:${c}"></i>${l}</li>`).join("")}<li><i class="repere"></i>Votre consommation</li></ul>`;
  $("#barres").innerHTML = `<svg viewBox="0 0 ${L} ${H}" role="group" aria-label="Production et consommation mensuelles">${lignes.join("")}${groupes.join("")}</svg><div id="bulle" hidden></div>`;
  $("#valeurs tbody").innerHTML = valeurs.map((m, i) => `<tr><td>${MOIS[i]}</td><td>${nombre(m.autoconsomme)}</td><td>${nombre(m.injecte)}</td><td>${nombre(m.consommation)}</td></tr>`).join("");

  const bulle = $("#bulle");
  const montrer = (g) => {
    const m = valeurs[g.dataset.mois];
    bulle.innerHTML = `<strong>${MOIS[g.dataset.mois]}</strong>${nombre(m.autoconsomme)} kWh utilisés sur place<br>${nombre(m.injecte)} kWh injectés<br>${nombre(m.consommation)} kWh consommés`;
    bulle.hidden = false;
    const cadre = $("#barres").getBoundingClientRect();
    const r = g.getBoundingClientRect();
    const demi = bulle.offsetWidth / 2;
    bulle.style.left = `${Math.min(Math.max(r.left + r.width / 2 - cadre.left, demi), cadre.width - demi)}px`;
    bulle.style.top = `${-bulle.offsetHeight - 4}px`;
  };
  document.querySelectorAll("#barres g.mois").forEach((g) => {
    g.addEventListener("pointerenter", () => montrer(g));
    g.addEventListener("focus", () => montrer(g));
    g.addEventListener("pointerleave", () => { bulle.hidden = true; });
    g.addEventListener("blur", () => { bulle.hidden = true; });
  });
}

demarrer();
