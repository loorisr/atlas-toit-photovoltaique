import assert from "node:assert/strict";
import test from "node:test";
import { adressesDe, batimentsDe, commune, departement, filtres, identifiants, libelle, reunir } from "../adresse.js";

const a = (street_number, street, street_rep = null) => ({ id: `${street_number}${street_rep}${street}`, street_number, street_rep, street });

test("un bâtiment de la carte peut réunir plusieurs bâtiments du RNB", () => {
  assert.deepEqual(identifiants("PYTJNS32YAGB"), ["PYTJNS32YAGB"]);
  assert.deepEqual(identifiants("6TA593C97TK3/CENK2657RY43"), ["6TA593C97TK3", "CENK2657RY43"]);
  assert.deepEqual([identifiants(""), identifiants(undefined)], [[], []]);
});

test("libellé d'une ou de plusieurs adresses", () => {
  assert.equal(libelle([a("139", "Avenue de Saint Simond")]), "139 Avenue de Saint Simond");
  assert.equal(libelle([a("137", "Avenue de Saint Simond", "bis")]), "137bis Avenue de Saint Simond");
  assert.equal(libelle([a("29", "Rue du Casino"), a("5", "Rue du Casino"), a("25", "Rue du Casino")]), "5, 25 et 29 Rue du Casino");
  assert.equal(libelle([a("20", "Rue de la Gare"), a("8", "Rue de la Gare"), a("32", "Rue de la Gare"), a("24", "Rue de la Gare")]), "8 à 32 Rue de la Gare");
});

test("la rue la plus représentée l'emporte, la première en cas d'égalité", () => {
  assert.equal(libelle([a("11", "Avenue Charles De Gaulle"), a("4", "Rue Pierre Brachet"), a("2", "Rue Pierre Brachet")]), "2 et 4 Rue Pierre Brachet");
  assert.equal(libelle([a("2", "Rue du Dauphin"), a("14", "Rue des Bains")]), "2 Rue du Dauphin");
});

test("adresses incomplètes", () => {
  assert.equal(libelle([]), null);
  assert.equal(libelle([a("", "boulevard de chantemerle")]), "Boulevard de chantemerle");
  assert.equal(libelle([{ id: "x", street: null, street_number: "3" }]), null);
});

test("lecture du RNB : doublons retirés, panne partielle ignorée", async (t) => {
  const demandes = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    demandes.push(String(url));
    if (url.includes("/PANNE/")) return { ok: false, status: 500 };
    if (url.includes("/address/")) return { ok: true, json: async () => ({ results: [{ rnb_id: "A", point: { coordinates: [5.9, 45.7] } }, { rnb_id: "B", point: null }] }) };
    return { ok: true, json: async () => ({ addresses: [a("1", "Rue X"), ...(url.includes("/B/") ? [a("3", "Rue X")] : [])] }) };
  });
  assert.equal(libelle(await adressesDe(["A", "B", "PANNE"])), "1 et 3 Rue X");
  assert.deepEqual(await batimentsDe("73008_2020_00139"), [{ id: "A", point: [5.9, 45.7] }]);
  assert.ok(demandes.at(-1).endsWith("/address/?cle_interop_ban=73008_2020_00139"));
});

test("commune et département d'une adresse, arrondissements compris", () => {
  assert.deepEqual(["75104", "13201", "13216", "69382"].map(commune), ["75056", "13055", "13055", "69123"]);
  assert.deepEqual(["13001", "69123", "73008", "38185"].map(commune), ["13001", "69123", "73008", "38185"]);
  assert.deepEqual(["01004", "2A004", "97411"].map(departement), ["01", "2A", "974"]);
});

test("au-delà de dix départements, les plus proches puis toute la France", () => {
  const n = (k) => Array.from({ length: k }, (_, i) => String(i + 1).padStart(2, "0"));
  assert.deepEqual(filtres(n(10)), [n(10)]);
  assert.deepEqual(filtres(n(11)), [n(10), null]);
  assert.deepEqual(filtres(n(96)), [n(10), null]);
});

test("les réponses sont réunies sans doublon, la plus pertinente d'abord", () => {
  const f = (id, score) => ({ properties: { id, score } });
  const ids = (reponses) => reunir(reponses).map((x) => x.properties.id);
  assert.deepEqual(ids([[f("a", 0.7), f("b", 0.6)], [f("c", 0.95), f("a", 0.7)]]), ["c", "a", "b"]);
  assert.deepEqual(ids([[f("a", 0.6), f("b", 0.7)]]), ["a", "b"]); // une seule réponse : l'ordre du service est gardé
});
