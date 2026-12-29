/**
 * Territoire à ouvrir : celui de « ?territoire= », sinon celui que montre la carte (« #carte=zoom/lat/lon »), sinon le premier.
 * Les `bornes` de deux départements voisins se recouvrent : on garde celui dont le centre est le plus proche.
 */
export function choisirTerritoire(territoires, recherche, ancre) {
  const nomme = territoires.find((t) => t.slug === new URLSearchParams(recherche).get("territoire"));
  if (nomme) return nomme;
  const [, lat, lon] = (new URLSearchParams(ancre.replace(/^#/, "")).get("carte") ?? "").split("/").map(Number);
  const ecart = ({ bornes: [o, s, e, n] }) => Math.hypot(lat - (s + n) / 2, (lon - (o + e) / 2) * Math.cos((lat * Math.PI) / 180));
  const [ici] = territoires
    .filter(({ bornes }) => bornes && lon >= bornes[0] && lat >= bornes[1] && lon <= bornes[2] && lat <= bornes[3])
    .sort((a, b) => ecart(a) - ecart(b));
  return ici ?? territoires[0];
}
