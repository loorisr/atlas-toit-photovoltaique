import assert from "node:assert/strict";
import test from "node:test";
import { choisirTerritoire, parDistance } from "../territoire.js";

const TOUS = [
  { slug: "savoie", bornes: [5.62, 45.05, 7.19, 45.94] },
  { slug: "haute-savoie", bornes: [5.8, 45.68, 7.05, 46.41] },
  { slug: "local" },
];
const choix = (recherche, ancre) => choisirTerritoire(TOUS, recherche, ancre).slug;

test("le territoire demandé passe avant tout", () => {
  assert.equal(choix("?territoire=haute-savoie", "#carte=17/45.57/5.92"), "haute-savoie");
  assert.equal(choix("?territoire=local", ""), "local");
});

test("un ancien lien, sans territoire, ouvre celui que montre la carte", () => {
  assert.equal(choix("", "#carte=18.5/45.8992/6.1294&toit=301121917,0"), "haute-savoie"); // Annecy, dans les deux cadres
  assert.equal(choix("", "#carte=18.5/45.69/5.91&toit=216414567,3"), "savoie"); // Aix-les-Bains, dans les deux cadres
});

test("sinon, le premier", () => {
  assert.equal(choix("", ""), "savoie");
  assert.equal(choix("?territoire=inconnu", "#carte=12/48.85/2.35"), "savoie");
  assert.equal(choix("", "#carte=abc"), "savoie");
});

test("les territoires sont triés par distance, ceux sans cadre à la fin", () => {
  const ordre = (lat, lon) => parDistance(TOUS, lat, lon).map((t) => t.slug);
  assert.deepEqual(ordre(45.57, 5.92), ["savoie", "haute-savoie", "local"]);
  assert.deepEqual(ordre(46.2, 6.4), ["haute-savoie", "savoie", "local"]);
  assert.deepEqual(TOUS.map((t) => t.slug), ["savoie", "haute-savoie", "local"]); // la liste d'origine ne change pas
});
