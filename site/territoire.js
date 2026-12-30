/** Territoires du plus proche au plus lointain d'un point, d'après le centre de leurs `bornes` ; ceux qui n'en ont pas viennent en dernier. */
export function parDistance(territoires, lat, lon) {
  const ecart = ({ bornes }) => {
    if (!bornes) return Infinity;
    const [o, s, e, n] = bornes;
    return Math.hypot(lat - (s + n) / 2, (lon - (o + e) / 2) * Math.cos((lat * Math.PI) / 180));
  };
  return territoires.map((t) => [ecart(t), t]).sort(([a], [b]) => (a === b ? 0 : a - b)).map(([, t]) => t);
}

/**
 * Territoire à ouvrir : celui de « ?territoire= », sinon celui que montre la carte (« #carte=zoom/lat/lon »), sinon le premier.
 * Les `bornes` de deux départements voisins se recouvrent : on garde celui dont le centre est le plus proche.
 */
export function choisirTerritoire(territoires, recherche, ancre) {
  const nomme = territoires.find((t) => t.slug === new URLSearchParams(recherche).get("territoire"));
  if (nomme) return nomme;
  const [, lat, lon] = (new URLSearchParams(ancre.replace(/^#/, "")).get("carte") ?? "").split("/").map(Number);
  const autour = territoires.filter(({ bornes }) => bornes && lon >= bornes[0] && lat >= bornes[1] && lon <= bornes[2] && lat <= bornes[3]);
  const [ici] = parDistance(autour, lat, lon);
  return ici ?? territoires[0];
}
