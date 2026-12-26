import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  JOURS, bilan, chauffeEau, conseiller, consommation, cout, panManuel, panneaux, productionPan, rentabilite, repartir, soleil, somme,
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

test("pan décrit à la main : le sud l'emporte, et l'horizontale rend le global", () => {
  const an = (pente, azimut) => somme(panManuel({ surface: 40, pente, azimut }, territoire).m);
  assert.ok(an(30, 180) > an(30, 90) && an(30, 90) > an(30, 0));
  const { direct, diffus } = territoire.climat;
  const attendu = somme(JOURS.map((j, m) => (j / 3000) * somme([0, 1, 2].map((t) => somme(direct[m][t].map((d, h) =>
    d * Math.max(0, soleil([15, 45, 74, 105, 135, 162, 198, 228, 258, 288, 318, 344][m], h + 0.5, latitude, longitude).sinH) + diffus[m][t][h]))))));
  proche(an(0, 180), attendu, 1e-6);
  const pan = panManuel({ surface: 40, pente: 30, azimut: 180 }, territoire);
  assert.equal(pan.n, 15);
  assert.deepEqual(panneaux(pan, 5, territoire.panneau), []);
});
