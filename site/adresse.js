// Lien entre bâtiments et adresses, d'après le Référentiel national des bâtiments (RNB).
// L'adresse la plus proche d'un toit est souvent celle du voisin : seul ce lien est fiable.

const RNB = "https://rnb-api.beta.gouv.fr/api/alpha/buildings";

async function lire(url) {
  const r = await fetch(url, { signal: AbortSignal.timeout(6000) });
  if (!r.ok) throw new Error(`${url} : ${r.status}`);
  return r.json();
}

/** Identifiants RNB d'un bâtiment de la carte, qui peut en réunir plusieurs : « A/B ». */
export const identifiants = (rnb) => (rnb ?? "").split("/").filter(Boolean);

/** Adresses des bâtiments RNB donnés, sans doublon. Un identifiant sans réponse est ignoré. */
export async function adressesDe(ids) {
  const reponses = await Promise.allSettled(ids.slice(0, 5).map((id) => lire(`${RNB}/${id}/`)));
  const toutes = reponses.flatMap((r) => r.value?.addresses ?? []);
  return [...new Map(toutes.map((a) => [a.id, a])).values()];
}

/** Bâtiments RNB d'une adresse de la Base Adresse Nationale : [{ id, point: [lon, lat] }]. */
export async function batimentsDe(cleBan) {
  const r = await lire(`${RNB}/address/?${new URLSearchParams({ cle_interop_ban: cleBan })}`);
  return (r.results ?? []).filter((b) => b.point).map((b) => ({ id: b.rnb_id, point: b.point.coordinates }));
}

/** Commune d'un code INSEE d'arrondissement (Paris, Marseille, Lyon) ; les autres codes ne changent pas. */
export const commune = (code) => ({ 751: "75056", 132: "13055" })[code.slice(0, 3)] ?? (code.startsWith("6938") ? "69123" : code);

export const departement = (code) => code.slice(0, code.startsWith("97") ? 3 : 2);

const DEPARTEMENTS_MAX = 10; // au-delà, le service d'adresses refuse la requête

/**
 * Filtres de départements à demander ensemble au service d'adresses. `departements` est trié du plus proche au plus lointain.
 * S'il y en a trop pour un seul filtre : les plus proches, sinon noyés parmi les rues du même nom, et toute la France (`null`).
 */
export const filtres = (departements) => (departements.length <= DEPARTEMENTS_MAX ? [departements] : [departements.slice(0, DEPARTEMENTS_MAX), null]);

/** Réunit les réponses de ces demandes, sans doublon, de la plus à la moins pertinente. */
export function reunir(reponses) {
  if (reponses.length === 1) return reponses[0];
  return [...new Map(reponses.flat().map((f) => [f.properties.id, f])).values()].sort((a, b) => b.properties.score - a.properties.score);
}

const NUMEROS_MAX = 3; // au-delà, on écrit « 20 à 32 »

/** « 139 Avenue de Saint Simond », « 5, 25 et 29 Rue du Casino »… ou null. Ne garde que la rue la plus représentée. */
export function libelle(adresses) {
  const rues = new Map();
  for (const a of adresses) {
    if (!a.street) continue;
    const cle = a.street.toLowerCase();
    const rue = rues.get(cle) ?? { nom: a.street[0].toUpperCase() + a.street.slice(1), numeros: new Set() };
    if (a.street_number) rue.numeros.add(`${a.street_number}${a.street_rep ?? ""}`);
    rues.set(cle, rue);
  }
  if (!rues.size) return null;
  const rue = [...rues.values()].reduce((x, y) => (y.numeros.size > x.numeros.size ? y : x));
  const n = [...rue.numeros].sort((x, y) => x.localeCompare(y, "fr", { numeric: true }));
  if (!n.length) return rue.nom;
  const texte = n.length > NUMEROS_MAX ? `${n[0]} à ${n.at(-1)}`
    : n.length > 1 ? `${n.slice(0, -1).join(", ")} et ${n.at(-1)}` : n[0];
  return `${texte} ${rue.nom}`;
}
