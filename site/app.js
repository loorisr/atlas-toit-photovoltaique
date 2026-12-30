import { adressesDe, batimentsDe, commune, departement, filtres, identifiants, libelle, reunir } from "./adresse.js";
import { choisirTerritoire, parDistance } from "./territoire.js";
import * as maplibre from "./vendor/maplibre-gl.mjs";
import {
  VOITURE_KWH_KM, bilan, chauffeEau, conseiller, consommation, panManuel, panneaux, pansRetenus, productionPan, rentabilite, repartir, somme, surfacesParClasse,
} from "./simulateur.js";

const $ = (s) => document.querySelector(s);
// L'espace fine insécable de Intl manque dans la police : on prend l'espace insécable
const nombre = (v, d = 0) => new Intl.NumberFormat("fr-FR", { maximumFractionDigits: d, minimumFractionDigits: d })
  .format(v).replaceAll("\u202f", "\u00a0");
const euros = (v) => `${nombre(Math.round(v))}\u00a0€`;
const arrondi = (v, pas) => Math.round(v / pas) * pas;
const MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
const GEOCODAGE = "https://data.geopf.fr/geocodage";
const ZOOM_DETAIL = 16;

/** Lit un fichier JSON, compressé ou non : un stockage de fichiers ne compresse pas lui-même ce qu'il envoie. */
async function lire(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} : ${r.status}`);
  const contenu = await r.blob();
  const [a, b] = new Uint8Array(await contenu.slice(0, 2).arrayBuffer());
  const gzip = a === 0x1f && b === 0x8b;
  return new Response(gzip ? contenu.stream().pipeThrough(new DecompressionStream("gzip")) : contenu).json();
}

const petitEcran = matchMedia("(max-width: 800px)");
const sansMouvement = matchMedia("(prefers-reduced-motion: reduce)");

let territoires; // tous ceux du site : voir territoires.json
let territoire; // celui de la page
let eco;
let carte;
let toit = null; // toit sélectionné et tout ce qui en découle

// ---------------------------------------------------------------- Démarrage

async function demarrer() {
  try {
    territoires = await lire("territoires.json");
    const choix = choisirTerritoire(territoires, location.search, location.hash);
    // Un lien copié doit rouvrir le même territoire
    if (territoires.length > 1) history.replaceState(history.state, "", `?territoire=${choix.slug}${location.hash}`);
    [territoire, eco] = await Promise.all([lire(`${choix.donnees}territoire.json`), lire("economie.json")]);
    territoire = { ...territoire, slug: choix.slug, donnees: choix.donnees };
  } catch (e) {
    annoncer("Les fichiers du dossier data/ manquent. Lancez l’outil de calcul pour les produire.", true);
    throw e;
  }
  document.title = `Atlas toit photovoltaïque – Cadastre solaire ${territoire.nom}`;
  $("#territoire").textContent = `Cadastre solaire, ${territoire.nom}`;
  afficherTerritoire();
  creerCarte();
  brancherRecherche();
  brancherSimulateur();
}

let effacement;
/** Message bref au-dessus de la page ; `durable` pour une erreur qui doit rester affichée. */
function annoncer(texte, durable = false) {
  clearTimeout(effacement);
  $("#message").textContent = texte;
  if (texte && !durable) effacement = setTimeout(() => { $("#message").textContent = ""; }, 5000);
}

function afficherTerritoire() {
  const c = territoire.communes;
  const total = (cle) => somme(c.map((v) => v[cle]));
  chiffres("#bilan", [
    [nombre(total("batiments")), "", "bâtiments analysés"],
    [nombre(total("kwc") / 1000), "MWc", "installables"],
    [nombre(total("mwh") / 1000), "GWh", "possibles par an"],
  ]);
  const parts = surfacesParClasse(c);
  $("#ensemble").innerHTML = barreDeClasses(parts, (v) => `${nombre((100 * v) / somme(parts))} %`);

  const tri = [...c].sort((x, y) => y.mwh - x.mwh);
  const lister = (nombreVisible) => {
    $("#communes").innerHTML = tri.slice(0, nombreVisible).map((v, i) => `<li><button type="button" data-commune="${i}" style="--part:${(100 * v.mwh) / tri[0].mwh}%"
      title="${nombre(v.batiments)} bâtiments, ${nombre(v.kwc / 1000, 1)} MWc installables"><span>${v.nom}</span><span>${nombre(v.mwh / 1000, 1)}</span><i></i></button></li>`).join("");
    $("#plus").hidden = nombreVisible >= tri.length;
  };
  lister(tri.length > 15 ? 10 : tri.length);
  $("#plus").textContent = `Voir les ${tri.length} communes`;
  $("#plus").addEventListener("click", () => {
    lister(tri.length);
    $("#communes li:nth-child(11) button").focus();
  });
  $("#communes").addEventListener("click", (ev) => {
    const bouton = ev.target.closest("button");
    if (!bouton) return;
    const [o, sud, e, n] = tri[bouton.dataset.commune].bornes;
    if (petitEcran.matches) scrollTo({ top: 0 });
    carte.fitBounds([[o, sud], [e, n]], { padding: 24, animate: !sansMouvement.matches });
  });
  $("#ailleurs").hidden = territoires.length < 2;
  $("#ailleurs p").replaceChildren(...territoires.map((t) => {
    const a = document.createElement("a");
    a.href = `?territoire=${t.slug}`;
    a.textContent = t.nom;
    if (t.slug === territoire.slug) a.setAttribute("aria-current", "page");
    return a;
  }));

  const date = new Date(territoire.date).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  $("#mise-a-jour").textContent = `Calcul du ${date}. Hypothèses économiques : ${eco.date}.`;

  const { teintes, bornes } = territoire.couleurs;
  $("#degrade").style.background = `linear-gradient(90deg, ${teintes.join(",")})`;
  $("#echelle").title = `De ${nombre(bornes[0])} à ${nombre(bornes.at(-1))} kWh/m² par an`;

  const { panneau, annees, ratio_performance: pr } = territoire;
  $("[data-annees]").textContent = `de ${annees[0]} à ${annees[1]}`;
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

/** Barre à trois classes (très approprié, approprié, peu approprié) et sa légende. */
function barreDeClasses(surfaces, valeur) {
  const total = Math.max(somme(surfaces), 1);
  const parts = [["tres", "Très approprié"], ["bien", "Approprié"], ["peu", "Peu approprié"]].map(([c, l], i) => [c, l, surfaces[i]]);
  return `<div class="barre" aria-hidden="true">${parts.filter((x) => x[2] > 0).map(([c, , v]) => `<span class="${c}" style="flex:${v / total}"></span>`).join("")}</div>
    <ul class="cles trois">${parts.map(([c, l, v]) => `<li><i class="${c}"></i>${l}<b>${valeur(v)}</b></li>`).join("")}</ul>`;
}

// ---------------------------------------------------------------- Carte

const TEINTES = ["match", ["get", "c"], 2, "#f6ad28", 1, "#db6a40", 0, "#6d3376", "#9a97a8"];

function wmts(couche, format) {
  return "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&STYLE=normal&TILEMATRIXSET=PM"
    + `&LAYER=${couche}&FORMAT=${format}&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}`;
}

const ouvertes = new Map();

/** Tuile d'une source répartie en plusieurs archives, pour que chacune reste assez petite pour l'hébergeur. */
function lireTuile(nom, z, x, y, signal) {
  const { racine, debuts } = territoire.archives[nom];
  // `debuts` donne la première tuile racine de chaque archive ; la vue d'ensemble est dans la première
  const id = z >= racine ? pmtiles.zxyToTileId(racine, x >> (z - racine), y >> (z - racine)) : 0;
  const cle = `${nom}-${debuts.findLastIndex((d) => d <= id)}`;
  if (!ouvertes.has(cle)) ouvertes.set(cle, new pmtiles.PMTiles(new URL(`${territoire.donnees}${cle}.pmtiles`, location.href).href));
  return ouvertes.get(cle).getZxy(z, x, y, signal);
}

function brancherArchives() {
  maplibre.addProtocol("mosaique", async ({ url }, annulation) => {
    const [, nom, ...zxy] = url.match(/^mosaique:\/\/(\w+)\/(\d+)\/(\d+)\/(\d+)$/);
    const tuile = await lireTuile(nom, ...zxy.map(Number), annulation.signal);
    return { data: tuile ? new Uint8Array(tuile.data) : nom === "batiments" ? new Uint8Array() : null };
  });
}

/** Tout ce qu'on sait d'un bâtiment de la carte. Le détail de ses pans n'est téléchargé qu'ici, au clic. */
async function lireFiche(f) {
  const p = f.properties;
  if (p.pans) return { ...p, cl: JSON.parse(p.cl), pans: JSON.parse(p.pans) }; // données d'avant la commande `alleger`
  const [z] = territoire.archives.fiches.zooms;
  const { x, y } = maplibre.MercatorCoordinate.fromLngLat(milieu(f));
  const tuile = await lireTuile("fiches", z, Math.floor(x * 2 ** z), Math.floor(y * 2 ** z));
  const fiche = JSON.parse(new TextDecoder().decode(tuile.data))[f.id];
  if (!fiche) throw new Error(`Bâtiment ${f.id} : pas de fiche`);
  return { ...p, ...fiche };
}

function creerCarte() {
  brancherArchives();
  const donnees = (nom) => {
    const [minzoom, maxzoom] = territoire.archives[nom].zooms;
    return { tiles: [`mosaique://${nom}/{z}/{x}/{y}`], minzoom, maxzoom, bounds: territoire.bornes };
  };
  const vide = { type: "FeatureCollection", features: [] };
  const [o, s, e, n] = territoire.bornes;
  const polygones = territoire.contour.type === "Polygon" ? [territoire.contour.coordinates] : territoire.contour.coordinates;
  const monde = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]];
  const source = "© <a href='https://geoservices.ign.fr/'>IGN</a>, <a href='https://www.cmsaf.eu/'>EUMETSAT</a>";

  // À lire avant de créer la carte, qui écrit aussitôt sa position dans l'adresse de la page
  const ancre = new URLSearchParams(location.hash.slice(1));
  carte = new maplibre.Map({
    container: "carte",
    hash: "carte",
    maxBounds: [[o - 1.5, s - 1], [e + 1.5, n + 1]],
    maxZoom: 21,
    minZoom: territoire.archives.batiments.zooms[0], // en dessous, plus aucun toit ne s’affiche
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
        potentiel: { type: "raster", ...donnees("potentiel"), tileSize: 512 },
        batiments: { type: "vector", ...donnees("batiments") },
        panneaux: { type: "geojson", data: vide },
        hors: {
          type: "geojson",
          data: { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [monde, ...polygones.map((p) => p[0])] } },
        },
      },
      layers: [
        { id: "fond", type: "background", paint: { "background-color": "#16141c" } },
        {
          // Vue d'ensemble : photo assombrie pour que les toits ressortent, couleurs réelles de près
          id: "photo", type: "raster", source: "photo",
          paint: {
            "raster-brightness-max": ["interpolate", ["linear"], ["zoom"], 12, 0.62, 15, 1],
            "raster-saturation": ["interpolate", ["linear"], ["zoom"], 12, -0.5, 15, 0],
          },
        },
        { id: "plan", type: "raster", source: "plan", layout: { visibility: "none" }, paint: { "raster-saturation": -0.7 } },
        // Très sombre de loin : hors de France, l'IGN renvoie des images blanches là où il n'a pas de photo
        { id: "hors", type: "fill", source: "hors", paint: { "fill-color": "#0f0c18", "fill-opacity": ["interpolate", ["linear"], ["zoom"], 11, 0.82, 15, 0.5] } },
        { id: "limite", type: "line", source: "hors", paint: { "line-color": "#ffffff", "line-opacity": 0.7, "line-width": 1.5 } },
        {
          id: "points", type: "circle", source: "batiments", "source-layer": "points", maxzoom: 13,
          paint: { "circle-color": TEINTES, "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 1.1, 11, 1.8, 13, 3.2] },
        },
        {
          id: "potentiel", type: "raster", source: "potentiel", minzoom: 14.5,
          paint: { "raster-opacity": ["interpolate", ["linear"], ["zoom"], 14.5, 0, 15, 0.88], "raster-fade-duration": 0 },
        },
        {
          id: "batiments", type: "fill", source: "batiments", "source-layer": "batiments",
          paint: {
            "fill-color": TEINTES,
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
  if (petitEcran.matches) carte.once("idle", () => { // laisse la place à la légende ; le bouton « i » la rouvre
    const mention = $(".maplibregl-ctrl-attrib");
    mention?.classList.remove("maplibregl-compact-show");
    mention?.removeAttribute("open");
  });
  window.carteSolaire = carte; // accès depuis la console et les tests
  carte.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-right");
  carte.addControl(new maplibre.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }), "top-right");
  carte.touchZoomRotate.disableRotation();

  // Le volet recouvre une partie de la carte : le centre utile est décalé d'autant
  const degager = () => carte.setPadding(petitEcran.matches ? { top: 72, bottom: 24, left: 0, right: 0 } : { top: 0, bottom: 40, left: 432, right: 0 });
  petitEcran.addEventListener("change", degager);
  degager();
  if (!ancre.has("carte")) carte.fitBounds(territoire.bornes, { padding: 24, animate: false });

  const aider = () => {
    $("#invite").hidden = carte.getZoom() >= ZOOM_DETAIL;
    $("#echelle").hidden = carte.getZoom() < 14.75 || $("#soleil").getAttribute("aria-pressed") !== "true";
  };
  carte.on("zoom", aider);
  aider();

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
    aider();
  });

  const partage = ancre.get("toit");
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

/** Plus grand bâtiment de la carte portant l'un des identifiants RNB donnés, s'il est chargé. */
function batimentRnb(ids) {
  if (!ids.length) return null;
  return carte.querySourceFeatures("batiments", { sourceLayer: "batiments" })
    .filter((f) => identifiants(f.properties.rnb).some((id) => ids.includes(id)))
    .sort((a, b) => b.properties.s - a.properties.s)[0] ?? null;
}

/** Va à un point et ouvre le toit qui porte un des identifiants `rnb`, sinon le plus proche dans `marge` pixels. */
function allerA(lngLat, zoom, marge = 4, adresse, rnb = []) {
  return new Promise((fini) => {
    carte.once("moveend", () => carte.once("idle", async () => {
      const f = batimentRnb(rnb) ?? batimentProche(carte.project(lngLat), marge);
      if (f) await choisir(f, undefined, adresse);
      fini(Boolean(f));
    }));
    carte.flyTo({ center: lngLat, zoom, duration: sansMouvement.matches ? 0 : 1600 });
    carte.triggerRepaint();
  });
}

// ---------------------------------------------------------------- Recherche d'adresse

function brancherRecherche() {
  const champ = $("#adresse");
  const liste = $("#propositions");
  const codes = new Set(territoire.communes.map((c) => c.code));
  // Territoire d'une adresse : celui de la page d'abord, puis les autres départements du site
  const territoireDe = (f) => {
    const code = commune(f.properties.citycode);
    return codes.has(code) ? territoire : territoires.find((t) => t.slug !== territoire.slug && t.departements.includes(departement(code)));
  };
  /** Départements de l'atlas : ceux de la page d'abord, puis du plus proche au plus lointain. */
  const departements = ({ lat, lng }) => [...new Set([...[...codes].map(departement), ...parDistance(territoires, lat, lng).flatMap((t) => t.departements)])];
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
    const centre = carte.getCenter();
    const reponses = await Promise.all(filtres(departements(centre)).map((filtre) => {
      const p = new URLSearchParams({ q: texte, limit: 20, autocomplete: 1, index: "address", lat: centre.lat, lon: centre.lng });
      if (filtre) p.set("depcode", filtre.join(",")); // sinon, les homonymes du reste de la France prennent toute la place
      return lire(`${GEOCODAGE}/search?${p}`);
    }));
    if (moi !== numero) return;
    resultats = reunir(reponses.map((r) => r.features)).filter(territoireDe).slice(0, 6);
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
    const couverts = territoires.length > 10 ? `les ${territoires.length} départements de l’atlas` : `les départements de l’atlas : ${new Intl.ListFormat("fr").format(territoires.map((t) => t.nom))}`;
    annoncer(resultats.length ? "" : `Aucune adresse trouvée dans ${couverts}.`);
  }
  const chercherSansEchec = () => chercher().catch(() => {
    annoncer("La recherche d’adresse ne répond pas. Vous pouvez naviguer directement sur la carte.");
  });

  async function aller(f) {
    clearTimeout(attente);
    numero++;
    champ.value = f.properties.label;
    fermer();
    champ.blur();
    annoncer("");
    const la = territoireDe(f);
    if (la !== territoire) {
      sessionStorage.setItem("adresse", JSON.stringify(f)); // effacé dès l'arrivée ; ne passe pas par l'adresse de la page
      location.assign(`?territoire=${la.slug}`);
      return;
    }
    if (petitEcran.matches) scrollTo({ top: 0 });
    const precis = f.properties.type === "housenumber";
    const [lng, lat] = f.geometry.coordinates;
    if (!precis) {
      const zoom = { street: 17.5, locality: 17 }[f.properties.type] ?? 14.5;
      carte.flyTo({ center: [lng, lat], zoom });
      annoncer("Choisissez votre toit sur la carte.");
      return;
    }
    // Le point d'adresse est souvent au portail, parfois plus près du voisin : le RNB dit quel est le bon bâtiment
    const lies = await batimentsDe(f.properties.id).catch(() => []);
    const cible = lies.length ? { lng: lies[0].point[0], lat: lies[0].point[1] } : { lng, lat };
    // Sans réponse, on prend le toit le plus proche. À ce zoom, 100 pixels font environ 30 m
    const trouve = await allerA(cible, 18.5, 100, f.properties.name, lies.map((b) => b.id));
    if (!trouve) annoncer("Pas de toit repéré à cette adresse. Choisissez le bon bâtiment sur la carte.");
    else if (!lies.length) annoncer("Toit le plus proche de cette adresse : vérifiez sur la carte que c’est le bon.");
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

  const venue = sessionStorage.getItem("adresse"); // choisie depuis un autre territoire
  sessionStorage.removeItem("adresse");
  if (venue) carte.once("load", () => aller(JSON.parse(venue)));
}

// ---------------------------------------------------------------- Toit choisi

const ACTIVITES = new Set(["Commercial et services", "Industriel", "Agricole", "Sportif"]);
const ORIENTATIONS = ["Nord", "Nord-est", "Est", "Sud-est", "Sud", "Sud-ouest", "Ouest", "Nord-ouest"];
const orientation = (a) => ORIENTATIONS[Math.round(a / 45) % 8];

/** Orientation d'un pan ; les degrés s'affichent au survol, au clavier ou au toucher. */
function celluleOrientation(p) {
  const avecBulle = (texte, bulle) => `<span class="orientation" tabindex="0">${texte}<span class="bulle" role="tooltip">${bulle}</span></span>`;
  if (p.p < 6) return p.t === 2 ? avecBulle("Plat", `Panneaux tournés vers ${p.a}° (sud = 180°)`) : "Plat";
  return avecBulle(`<svg aria-hidden="true" style="rotate:${p.a}deg"><use href="#i-fleche"/></svg>${orientation(p.a)}`, `${p.a}° (sud = 180°)`);
}

/** Milieu de l'emprise d'un bâtiment (ou du morceau présent dans la tuile). */
function milieu(f) {
  const xy = f.geometry.coordinates.flat(f.geometry.type === "Polygon" ? 1 : 2);
  const [lons, lats] = [0, 1].map((k) => xy.map((c) => c[k]));
  return { lng: (Math.min(...lons) + Math.max(...lons)) / 2, lat: (Math.min(...lats) + Math.max(...lats)) / 2 };
}

let marque = null;
/** Entoure un seul bâtiment, ou aucun si `id` est nul. */
function marquer(id) {
  for (const [cle, choisi] of [[marque, false], [id, true]]) {
    if (cle !== null) carte.setFeatureState({ source: "batiments", sourceLayer: "batiments", id: cle }, { choisi });
  }
  marque = id;
}

const PAS_DE_RESULTAT = {
  absent: "Le relevé laser ne couvre pas encore ce bâtiment.",
  recent: "Ce bâtiment est plus récent que le relevé laser : son toit n’a pas pu être mesuré.",
  illisible: "Le relevé laser ne permet pas de reconnaître la forme de ce toit, souvent parce qu’il est petit ou caché par des arbres.",
};

/** Adresse d'un bâtiment. Si le RNB ne la connaît pas, la rue la plus proche, sans numéro : ce serait peut-être celui du voisin. */
async function nommer(rnb, lieu) {
  const nom = libelle(await adressesDe(rnb));
  if (nom) return nom;
  const a = (await lire(`${GEOCODAGE}/reverse?lon=${lieu.lng}&lat=${lieu.lat}&index=address&limit=1`)).features[0]?.properties;
  return a && a.distance < 60 ? a.street ?? null : null;
}

let clics = 0; // numéro du dernier toit demandé

async function choisir(f, nombreVoulu, adresse) {
  const moi = ++clics;
  marquer(f.id); // tout de suite : la fiche peut se faire attendre
  let p;
  try {
    p = await lireFiche(f);
  } catch (e) {
    if (moi !== clics) return;
    marquer(toit?.id ?? null);
    annoncer("Le détail de ce toit n’a pas pu être chargé. Réessayez dans un instant.");
    console.error(e);
    return;
  }
  if (moi !== clics) return; // un autre toit a été choisi entre-temps
  const lieu = milieu(f);
  toit = { id: f.id, lieu, surface: p.s, classes: p.cl, usage: p.u, motif: p.motif, horizon: p.h ?? "", coutSaisi: null };
  toit.commune = territoire.communes.find((c) => c.code === p.co);
  toit.zone = { ...territoire, ...territoire.zones[toit.commune.zone] }; // soleil et climat du secteur

  $("#titre").textContent = adresse ?? "Votre toit";
  if (!adresse) nommer(identifiants(p.rnb), lieu).then((nom) => {
    if (nom && toit?.id === f.id) $("#titre").textContent = nom;
  }).catch(() => {}); // sans adresse, le titre par défaut suffit

  const pro = ACTIVITES.has(toit.usage);
  document.querySelector(`[name=presence][value=${pro ? "activite" : "absent"}]`).checked = true;
  $("#kwh").value = pro ? Math.max(5000, arrondi(toit.surface * 40, 1000)) : 4500;
  $("#prix").value = eco.prix_kwh;

  $("#accueil").hidden = true;
  $("#resultat").hidden = false;
  document.body.classList.add("toit");
  carte.resize();
  ouvrirOnglet("o-toit");
  const manuel = Boolean(toit.motif);
  $("#manuel").hidden = !manuel;
  $("#classes").hidden = manuel;
  $("#reculs").hidden = manuel;
  $("#autres-pans").hidden = true;
  if (manuel) {
    $("#m-ombres").textContent = toit.horizon ? "L’ombre des montagnes est comptée, pas celle des arbres ni des voisins."
      : "Les ombres des arbres, des voisins et des montagnes ne sont pas comptées ici.";
    $("#verdict").textContent = `${PAS_DE_RESULTAT[toit.motif]} Vous pouvez le décrire vous-même.`;
    resumer("", "Toit non mesuré");
    $("#m-surface").value = Math.max(5, Math.round(toit.surface / 2));
    simulerManuel(nombreVoulu);
  } else {
    toit.tousLesPans = p.pans;
    const autres = toit.tousLesPans.filter((pan) => pan.f);
    afficherClasses(p.n, autres.length > 0);
    $("#autres-pans").hidden = !autres.length;
    $("#tous-pans").checked = nombreVoulu > p.n; // un lien partagé peut compter ces pans
    if (autres.length) {
      const n = somme(autres.map((pan) => pan.n));
      const recu = somme(autres.map((pan) => pan.n * somme(pan.m))) / n;
      $("#effet-tous-pans").textContent = `${nombre(n)} panneau${n > 1 ? "x" : ""} ${p.n ? "de plus" : `possible${n > 1 ? "s" : ""}`}, `
        + `avec ${nombre(100 * (1 - recu / territoire.optimum))} % de soleil en moins qu’à l’orientation idéale.`;
    }
    equiper(pansRetenus(toit.tousLesPans, $("#tous-pans").checked), nombreVoulu);
  }
  $("#contenu").scrollTop = 0;
  if (petitEcran.matches) { // la carte vient de rétrécir : on garde le toit en vue
    scrollTo({ top: 0 });
    carte.easeTo({ center: lieu, animate: !sansMouvement.matches });
  }
}

function resumer(classe, texte) {
  $("#sous-titre").innerHTML = `<i class="${classe}"></i>${texte}, ${nombre(toit.surface)} m² ${toit.motif ? "au sol" : "de toit"}, ${toit.commune.nom}`;
}

function ouvrirOnglet(id) {
  document.querySelectorAll("[role=tab]").forEach((o) => {
    const actif = o.id === id;
    o.setAttribute("aria-selected", actif);
    o.tabIndex = actif ? 0 : -1;
    $(`#${o.getAttribute("aria-controls")}`).hidden = !actif;
  });
}

function afficherClasses(max, autresPans) {
  const [tres, bien, peu] = toit.classes;
  $("#verdict").textContent = max === 0 && autresPans ? "Ce toit se prête mal au solaire : des panneaux y tiendraient, mais ils recevraient peu de soleil."
    : max === 0 ? "Ce toit se prête mal au solaire : trop petit, trop découpé ou trop à l’ombre pour y poser des panneaux."
    : tres >= 15 ? `Ce toit se prête bien au solaire : ${nombre(tres)} m² reçoivent beaucoup de soleil.`
      : "Ce toit peut accueillir des panneaux, avec un ensoleillement moyen.";
  if (max === 0) resumer("peu", "Peu adapté");
  else if (tres >= 15) resumer("tres", "Bien exposé");
  else resumer("bien", "Exposition moyenne");
  $("#classes").innerHTML = barreDeClasses([tres, bien, peu], (v) => `${nombre(v)} m²`);
}

function simulerManuel(nombreVoulu) {
  const pan = panManuel({
    surface: Math.min(Math.max(Number($("#m-surface").value) || 0, 0), 5000),
    azimut: Number($("#m-azimut").value),
    pente: Number($("#m-pente").value),
    horizon: toit.horizon,
  }, toit.zone);
  toit.tousLesPans = [pan];
  equiper([pan], nombreVoulu);
}

/** Adopte une liste de pans et lance la simulation. */
function equiper(pans, nombreVoulu) {
  toit.pans = pans;
  toit.max = somme(pans.map((pan) => pan.n));
  toit.productions = pans.map((pan) => (pan.n ? productionPan(pan, toit.zone) : null));
  $("#resultat").classList.toggle("inapte", toit.max === 0);
  if (toit.max) {
    $("#nombre").max = toit.max;
    conseilEtSimuler(nombreVoulu);
  } else {
    dessinerPanneaux([]);
    adresseDuToit(0);
  }
}

function quitter() {
  clics++; // une fiche encore en route ne doit pas rouvrir le volet
  marquer(null);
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
  for (const s of ["#kwh", "#eau", "#chauffage", "#voiture", "#km", "#recharge", "#presence", "#prix"]) $(s).addEventListener("input", () => conseilEtSimuler(Number($("#nombre").value)));
  $("#personnes").addEventListener("input", thermique);
  $("#manuel").addEventListener("input", () => simulerManuel());
  $("#tous-pans").addEventListener("change", (ev) => {
    toit.coutSaisi = null;
    equiper(pansRetenus(toit.tousLesPans, ev.target.checked), toit.max ? Number($("#nombre").value) : undefined);
  });
  $("#manuel").addEventListener("submit", (ev) => ev.preventDefault());
  $("#conseil").addEventListener("click", (ev) => {
    if (ev.target.closest("button")) { $("#nombre").value = toit.conseil; toit.coutSaisi = null; simuler(); }
  });
  $("#ouvrir-methode").addEventListener("click", () => $("#methode").showModal());
  const onglets = [...document.querySelectorAll("[role=tab]")];
  $("#onglets").addEventListener("click", (ev) => { if (ev.target.id) ouvrirOnglet(ev.target.id); });
  $("#onglets").addEventListener("keydown", (ev) => {
    const pas = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
    if (!pas) return;
    const o = onglets[(onglets.indexOf(document.activeElement) + pas + onglets.length) % onglets.length];
    ouvrirOnglet(o.id);
    o.focus();
  });
  $("#partager").addEventListener("click", async () => {
    // Le lien vise le toit, même si la carte a été déplacée depuis
    const { lng, lat } = toit.lieu;
    const p = new URLSearchParams(location.hash.slice(1));
    p.set("carte", `19/${lat.toFixed(6)}/${lng.toFixed(6)}`);
    history.replaceState(null, "", `#${decodeURIComponent(p)}`);
    try {
      await navigator.clipboard.writeText(location.href);
      annoncer("Lien copié");
    } catch {
      annoncer("Copiez l’adresse de la page pour partager ce toit.");
    }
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
    voiture: $("#voiture").checked
      ? { km: Math.min(Math.max(Number($("#km").value) || 0, 0), 100000), recharge: $("#recharge").value } : null,
  };
}

const hypotheses = () => ({ ...eco, prix_kwh: Math.max(Number($("#prix").value) || 0, 0) });

/** Recalcule la taille conseillée ; `n` conserve le choix en cours s'il est donné. */
function conseilEtSimuler(n) {
  const saisie = lireSaisie();
  toit.voiture = saisie.voiture;
  toit.conso = consommation(saisie);
  toit.consoSansVoiture = consommation({ ...saisie, voiture: null });
  $("#details-voiture").hidden = $("#hors-voiture").hidden = !saisie.voiture;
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
  $("#nombre-valeur").textContent = `${nombre(n)} panneau${n > 1 ? "x" : ""}`;
  $("#puissance").textContent = puissance;
  $("#nombre").style.setProperty("--part", `${toit.max > 1 ? (100 * (n - 1)) / (toit.max - 1) : 100}%`);
  $("#nombre").setAttribute("aria-valuetext", `${n} panneaux, ${puissance}`);
  $("#conseil").innerHTML = `Ce toit peut en porter ${nombre(toit.max)}. `
    + (n === toit.conseil
      ? e.gain >= 0 ? "Cette taille est la plus rentable pour votre consommation."
        : "Avec ces hypothèses, aucune taille ne se rembourse : celle-ci est la moins coûteuse."
      : `<button type="button" class="lien">Revenir à la taille la plus rentable : ${nombre(toit.conseil)}</button>`);
  chiffres("#essentiel", [
    [nombre(arrondi(r.production, 10)), "", "kWh par an"],
    [euros(arrondi(e.economie + e.vente, 10)), "", "gagnés la 1re année"],
    [`${e.retour === null ? `> ${h.duree_annees}` : nombre(Math.ceil(e.retour))} ans`, "", "pour rembourser"],
  ]);
  $("#rendement").textContent = `Rendement moyen : ${nombre(r.production / kwc)} kWh par an et par kWc installé.`;
  $("#pans tbody").innerHTML = toit.pans.map((p, i) => `<tr class="${repartition[i] ? "" : "inutilise"}">
    <td>${celluleOrientation(p)}</td><td>${p.p}°</td><td>${nombre(p.s)} m²</td><td>${nombre(somme(p.m))}</td>
    <td>${repartition[i]} sur ${toit.tousLesPans[i].n}</td></tr>`).join("");

  chiffres("#chiffres", [
    [`${nombre((100 * r.autoconsomme) / r.production)} %`, "", "de la production utilisée sur place"],
    [`${nombre((100 * r.autoconsomme) / r.consommation)} %`, "", "de votre consommation couverte"],
  ]);
  graphique(r.mois);
  if (toit.voiture) {
    const { autoconsomme } = bilan(toit.productions, repartition, toit.consoSansVoiture, wc);
    const solaire = r.autoconsomme - autoconsomme;
    $("#effet-voiture").textContent = `La recharge ajoute ${nombre(arrondi(toit.voiture.km * VOITURE_KWH_KM, 10))} kWh par an. `
      + (solaire < 100 ? "À ces heures-là, elle ne profite presque pas des panneaux et ne change donc pas leur rentabilité."
        : `Elle utilise ${nombre(arrondi(solaire, 10))} kWh solaires qui auraient été injectés, soit ${euros(arrondi(solaire * h.prix_kwh, 10))} d’achats évités la 1re année.`)
      + (toit.voiture.recharge === "jour" ? " Cela suppose une voiture présente chez vous en journée, et une recharge lente ou qui suit le soleil." : "");
  }

  chiffres("#budget", [
    [euros(arrondi(e.cout, 100)), "", "de coût estimé, pose comprise"],
    [signe(e.gain), "", `de bilan au bout de ${h.duree_annees} ans`],
  ]);
  courbe(e);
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
  const r = chauffeEau(pan, personnes, toit.zone.climat.temperature);
  $("#thermique").textContent = `Avec ${nombre(r.surface)} m² de capteurs sur le pan orienté ${orientation(pan.a).toLowerCase()} (${pan.a}°), `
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
    return `<g class="cran" tabindex="0" data-i="${i}" aria-label="${MOIS[i]} : ${nombre(m.autoconsomme)} kWh utilisés sur place, ${nombre(m.injecte)} injectés, ${nombre(m.consommation)} consommés">
      <rect class="cible" x="${x0}" y="0" width="${bande}" height="${H - bas}"/>
      ${colonne("auto", x, 0, m.autoconsomme, !deux)}${deux ? colonne("injecte", x, m.autoconsomme + ecart, m.production, true) : ""}
      <line class="conso" x1="${x0 + 1}" x2="${x0 + bande - 1}" y1="${y(m.consommation)}" y2="${y(m.consommation)}"/>
      <text x="${x0 + bande / 2}" y="${H - 6}" text-anchor="middle">${MOIS[i][0].toUpperCase()}</text></g>`;
  });
  $("#legende").innerHTML = `<ul class="cles">${SERIES.map(([, l, c]) => `<li><i style="background:${c}"></i>${l}</li>`).join("")}<li><i class="repere"></i>Votre consommation</li></ul>`;
  $("#barres").innerHTML = `<svg viewBox="0 0 ${L} ${H}" role="group" aria-label="Production et consommation mensuelles">${lignes.join("")}${groupes.join("")}</svg><div class="bulle" hidden></div>`;
  $("#valeurs tbody").innerHTML = valeurs.map((m, i) => `<tr><td>${MOIS[i]}</td><td>${nombre(m.autoconsomme)}</td><td>${nombre(m.injecte)}</td><td>${nombre(m.consommation)}</td></tr>`).join("");

  brancherBulle("#barres", (i) => {
    const m = valeurs[i];
    return `<strong>${MOIS[i]}</strong>${nombre(m.autoconsomme)} kWh utilisés sur place<br>${nombre(m.injecte)} kWh injectés<br>${nombre(m.consommation)} kWh consommés`;
  });
}

/** Montant signé, arrondi à la centaine. */
const signe = (v) => {
  const a = arrondi(Math.abs(v), 100);
  return `${a === 0 ? "" : v < 0 ? "−" : "+"}${euros(a)}`;
};

/** Bilan cumulé année après année, avec l'année du remboursement s'il a lieu. */
function courbe({ cumuls, retour }) {
  const L = 380, H = 190, gauche = 56, droite = 10, bas = 22, dessus = 20;
  const fin = cumuls.length - 1;
  const [min, max] = [Math.min(...cumuls), Math.max(...cumuls, 0)];
  const pas = graduation(max - min);
  const [v0, v1] = [Math.floor(min / pas) * pas, Math.ceil(max / pas) * pas];
  const x = (a) => gauche + ((L - gauche - droite) * a) / fin;
  const y = (v) => dessus + (H - bas - dessus) * (1 - (v - v0) / (v1 - v0));
  let svg = "";
  for (let v = v0; v <= v1 + 1e-6; v += pas) {
    svg += `<line class="${Math.abs(v) < 1e-6 ? "zero" : "grille"}" x1="${gauche}" x2="${L}" y1="${y(v)}" y2="${y(v)}"/>`
      + `<text x="${gauche - 8}" y="${y(v) + 4}" text-anchor="end">${v < 0 ? "−" : ""}${nombre(Math.abs(v))}</text>`;
  }
  for (let a = 0; a <= fin; a += 5) svg += `<text x="${x(a)}" y="${H - 4}" text-anchor="middle">${a === 0 ? "Pose" : `${a}\u00a0ans`}</text>`;
  svg += `<path class="courbe" d="M${cumuls.map((v, a) => `${x(a)} ${y(v)}`).join("L")}"/>`;
  if (retour !== null) {
    // La courbe monte : la place est libre au-dessus à gauche, ou en dessous à droite
    const aGauche = x(retour) > 180;
    svg += `<circle class="point" cx="${x(retour)}" cy="${y(0)}" r="5"/><text class="fort" x="${x(retour)}" y="${y(0) + (aGauche ? -10 : 20)}" text-anchor="${aGauche ? "end" : "start"}">Remboursé en ${nombre(Math.ceil(retour))} ans</text>`;
  } else svg += `<text class="fort" x="${L}" y="${cumuls[fin] > cumuls[0] ? Math.min(y(cumuls[fin]) + 34, H - bas - 6) : y(cumuls[fin]) - 10}" text-anchor="end">${signe(cumuls[fin])}</text>`;
  const largeur = x(1) - x(0);
  svg += cumuls.map((v, a) => `<g class="cran" tabindex="0" data-i="${a}" aria-label="${a} ans : ${signe(v)}">
    <rect class="cible" x="${x(a) - largeur / 2}" y="0" width="${largeur}" height="${H - bas}"/><circle class="point" cx="${x(a)}" cy="${y(v)}" r="4.5"/></g>`).join("");
  $("#cumul").innerHTML = `<svg viewBox="0 0 ${L} ${H}" role="group" aria-label="Bilan cumulé sur ${fin} ans">${svg}</svg><div class="bulle" hidden></div>`;
  brancherBulle("#cumul", (a) => `<strong>${Number(a) ? `Après ${a} an${a > 1 ? "s" : ""}` : "À la pose"}</strong>${signe(cumuls[a])}`);
}

/** Affiche `texte(i)` au survol et au clavier sur chaque cran d'un graphique. */
function brancherBulle(cible, texte) {
  const trace = $(cible);
  const bulle = trace.querySelector(".bulle");
  const montrer = (g) => {
    bulle.innerHTML = texte(g.dataset.i);
    bulle.hidden = false;
    const cadre = trace.getBoundingClientRect();
    const r = g.getBoundingClientRect();
    const demi = bulle.offsetWidth / 2;
    bulle.style.left = `${Math.min(Math.max(r.left + r.width / 2 - cadre.left, demi), cadre.width - demi)}px`;
    bulle.style.top = `${-bulle.offsetHeight - 4}px`;
  };
  trace.querySelectorAll("g.cran").forEach((g) => {
    g.addEventListener("pointerenter", () => montrer(g));
    g.addEventListener("focus", () => montrer(g));
    g.addEventListener("pointerleave", () => { bulle.hidden = true; });
    g.addEventListener("blur", () => { bulle.hidden = true; });
  });
}

demarrer();
