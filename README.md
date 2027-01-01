# Atlas toit photovoltaïque

Un cadastre solaire gratuit, au code ouvert et sans usage commercial, pour n'importe quel territoire de France métropolitaine couvert par le LiDAR HD de l'IGN.
On cherche son adresse, on clique sur son toit, et on voit combien de panneaux il peut porter, ce qu'ils produiraient et ce qu'ils rapporteraient.

**[Ouvrir l'atlas](https://loorisr.github.io/atlas-toit-photovoltaique/)**

![Toits de Chambéry colorés selon leur ensoleillement](site/apercu.jpg)

![Fiche d'un toit de Chambéry : panneaux posés, production et durée de remboursement](captures/fiche.jpg)

- **`site/`** : une page statique. Ni serveur d'application, ni base de données, ni clé d'API, ni étape de construction.
- **`outil/`** : un programme Python hors ligne qui télécharge les données ouvertes, calcule tout et écrit les fichiers de `site/data/`.

```
données ouvertes ──► outil (hors ligne) ──► potentiel-*.pmtiles   image de l'ensoleillement
                                            batiments-*.pmtiles   forme et classe des toits
                                            fiches-*.pmtiles      détail d'un toit, lu au clic : pans, panneaux posés
                                            territoire.json       climat, réglages, bilan par commune
                                                  │
                                                  ▼
                               page statique : carte + simulation dans le navigateur
```

[PMTiles](https://docs.protomaps.com/pmtiles/) range toutes les tuiles d'une carte dans un seul fichier, lu par morceaux grâce aux requêtes HTTP `Range`. C'est ce qui permet de se passer de serveur.
Les grands territoires sont répartis en plusieurs archives de 45 Mo au plus, car GitHub refuse les fichiers de plus de 100 Mo.

Le site en ligne est réparti entre deux hébergements : GitHub Pages pour la page, un espace de stockage Scaleway pour les données (voir *Mettre en ligne*).

## Voir le site

```bash
cd outil
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cadastre-solaire servir          # http://localhost:8000
```

Les cartes viennent alors du même stockage que le site en ligne, qui n'autorise que ce port. Pour vos propres calculs, voir ci-dessous.
`python -m http.server` ne convient pas pour lire des cartes locales : il ignore les requêtes `Range`.

## Calculer un territoire

Un territoire se décrit en quelques lignes (`outil/territoires/`) :

```toml
nom = "Savoie"
slug = "savoie"
departement = "73"          # ou ["73", "74"], ou : epci = "200068674", ou : communes = ["73008", "73051"]

[parametres]                # facultatif, voir config.py
panneau_wc = 450
```

```bash
cadastre-solaire tout territoires/savoie.toml
```

La commande enchaîne `telecharger`, `calculer` et `publier`, qui existent aussi séparément. Tout est mis en cache dans `outil/cache/` : une étape interrompue reprend où elle en était.

Le résultat arrive dans `site/data/`, que git ignore. Pour l'afficher, ajoutez une ligne à `site/territoires.json`, en premier pour qu'il s'ouvre par défaut :

```json
{ "slug": "savoie", "nom": "Savoie", "departements": ["73"], "donnees": "data/" }
```

`donnees` est l'adresse du dossier qui contient `territoire.json` et les archives. `departements` sert à la recherche d'adresse, qui ouvre d'elle-même le bon territoire. `bornes` (ouest, sud, est, nord), facultatif, sert à ouvrir le bon territoire quand un lien n'en nomme aucun, et à chercher d'abord les adresses proches quand l'atlas compte plus de dix départements.

Mesuré avec 4 cœurs :

| | Grand Lac | Savoie | Savoie et Haute-Savoie |
|---|---|---|---|
| Communes | 28 | 273 | 552 |
| Bâtiments analysés | 35 135 | 248 532 | 625 349 |
| `telecharger` | 4 min 30 | environ 1 h 15 (*) | environ 3 h avec le calcul (**) |
| `calculer` | 2 min | 30 min, dont une partie à attendre le téléchargement | compris ci-dessus |
| `publier` | 1 min | 13 min | 32 min |
| Cache | 3 Go | 42 Go | une centaine de Go (**) |
| `site/data/` | 28 Mo | 174 Mo | 504 Mo |

(*) Avec deux téléchargements en parallèle : le service de l'IGN met 5 à 7 secondes par dalle de 1 km², et c'est lui qui fixe la durée. Prévoyez environ 2 h avec la seule commande `telecharger`.

(**) Calculé au fil de l'eau : chaque relevé laser a été effacé une fois sa dalle calculée, pour ne pas garder tout le cache. La commande `tout` conserve les relevés : la taille indiquée est une estimation.

Comptez environ 0,8 Ko publié par bâtiment.

### Convertir des données déjà publiées

Avant la séparation des fiches, les tuiles de bâtiments portaient le détail de tous les pans, et chaque visiteur le téléchargeait pour tous les toits à l'écran. Le site lit encore ces données. Pour les convertir sur place, sans refaire le calcul :

```bash
cadastre-solaire alleger dossier/savoie dossier/isere      # dossiers qui contiennent territoire.json
```

Une même promenade dans Chambéry passe ainsi de 4 à 1,9 Mo téléchargés. La taille totale ne change pas. Comptez une à deux minutes pour 600 000 bâtiments.
En renvoyant les fichiers, retirez du stockage les archives `batiments-*` devenues inutiles : il y en a moins qu'avant.

## Mettre en ligne

Le dossier `site/` se dépose tel quel sur n'importe quel hébergement qui accepte les requêtes `Range` (GitHub Pages, Netlify, Cloudflare, OVH, Nginx, Apache…).
Pour GitHub Pages, activez *Settings → Pages → Source : GitHub Actions* ; le workflow `site.yml` publie alors à chaque changement sur `main`.

GitHub Pages limite un site à 1 Go, d'où un stockage à part pour les données. Le nôtre est un espace Scaleway (`atlas-toit-photovoltaique`, région `fr-par`), rempli par le dépôt privé `atlas-toit-donnees` : à chaque envoi, un workflow y copie les fichiers. Tout stockage convient s'il accepte les requêtes `Range` et si ses règles CORS autorisent l'adresse du site et exposent l'en-tête `ETag`.
`territoire.json` est écrit compressé (gzip), car un tel stockage ne compresse pas ce qu'il envoie : le site le reconnaît, sans réglage à faire.

Tant que Pages n'est pas activé, le workflow se limite aux tests. Après l'activation, lancez-le une fois à la main (*Actions → Site → Run workflow*).

## Entretenir

`site/economie.json` contient le prix de l'électricité, le tarif d'achat et les coûts d'installation. **Ces valeurs bougent : relisez-les au moins une fois par an.** Elles se modifient sans relancer l'outil.

## Méthode

1. **Relief et obstacles.** Le MNS LiDAR HD (un point tous les 50 cm) donne la forme des toits, des arbres et des cheminées. Pour chaque point de toit, on cherche l'horizon dans 60 directions : obstacles jusqu'à 120 m, puis montagnes jusqu'à 40 km avec courbure terrestre. L'horizon est comparé à la position du soleil toutes les 20 minutes, trois jours par mois : l'ombre d'une cheminée tourne donc avec lui. Au-delà de la frontière, où le modèle de l'IGN s'arrête, le relief vient de Copernicus.
2. **Rayonnement.** Dix ans de mesures satellite horaires (SARAH-3) sont résumés en une année type. Un point climatique est relevé par maille habitée de 15 km, au centre de sa population, et chaque commune mélange les points voisins. Le rayonnement direct est ajouté quand le soleil dépasse l'horizon du point, le diffus selon la part de ciel visible (modèle de Hay-Davies).
3. **Pans de toit.** Ajustement de plans locaux, croissance de régions, fusion des voisins coplanaires. L'emprise BD TOPO suit les murs, donc chaque pan peut déborder de 2,5 m s'il reste dans son plan.
4. **Calepinage.** Sur chaque pan, on cherche les rangs qui posent le plus de panneaux, à 30 cm des bords et obstacles (50 cm sur un toit plat), là où l'ensoleillement atteint 70 % du meilleur plan possible (« approprié ») ; « très approprié » commence à 80 %. Ce meilleur plan est une moyenne du territoire, pondérée par la population : une couleur veut dire la même chose partout, mais un même toit peut changer de classe si on agrandit le territoire. Un toit plat reçoit des rangées inclinées à 10°, chacune un peu à l'ombre de la précédente. Un pan sans aucune place appropriée est calepiné quand même, à partir de 40 % (`seuil_pose`) : le site le propose en option, et il ne compte pas dans les totaux. La production se calcule avec les seuls points situés sous les panneaux. Un point isolé qui dépasse de moins de 30 cm (tuile, crochet, bruit de mesure) n'est pas un obstacle, et un rang peut se décaler par rapport aux autres s'il porte ainsi plus de panneaux.
5. **Simulation.** Dans le navigateur : production et consommation heure par heure sur 36 journées types, en tenant compte de l'heure des ombres (chaque pan est publié avec son horizon médian, dans 36 directions), autoconsommation, recharge d'une voiture électrique, budget sur 25 ans, chauffe-eau solaire (méthode f-chart).

Un bâtiment sans résultat reste cliquable : trop récent pour le relevé laser, ou toit non reconnu. Le site l'explique et propose de décrire le pan à la main (surface, pente, orientation). Seule l'ombre des montagnes est alors comptée.

### Vérifications

- Énergie : le rayonnement recomposé sur un plan horizontal redonne le global mesuré à 0,1 % près (1 365 pour 1 364 kWh/m²/an).
- Noyau d'ombrage : comparé à la formule analytique sans obstacle, puis à des murs et des crêtes dont l'effet est connu (`outil/tests/`).
- Comparaison avec le jeu national « potentiel solaire des bâtiments » diffusé par l'IGN, sur deux dalles du centre d'Aix-les-Bains : même classement des bâtiments (corrélation de rang 0,82 et 0,86). Les valeurs absolues ne sont pas comparables, faute de documentation sur l'unité de ce jeu.
- **À faire** : comparaison avec PVGIS, dont l'interface était en maintenance lors du premier calcul.

### Limites connues

- Le relevé laser a quelques années : une construction ou un arbre abattu depuis n'apparaît pas.
- Une antenne, un câble ou un mât fin échappe en général au relevé laser : son ombre n'est pas comptée.
- Un panneau à moitié à l'ombre perd en réalité un peu plus que la moitié de sa production : cette perte électrique n'est pas comptée.
- Les arbres sont opaques toute l'année, ce qui pénalise un peu les toits bordés de feuillus en hiver.
- Le climat est le même dans toute une commune. En Savoie et Haute-Savoie, il change de 0,3 % en général entre deux communes voisines, et de 8 % au plus.
- Pour la saisie manuelle d'un toit, le site prend le point climatique le plus proche, sans mélange.
- En altitude, la neige posée sur les panneaux n'est pas comptée, et le satellite peut la prendre pour des nuages : l'hiver y est moins fiable.
- Les pertes de production sont forfaitaires (20 %).
- Une fenêtre de toit posée à fleur n'est pas visible dans le relevé laser : des panneaux peuvent la recouvrir.
- La recharge de la voiture est répartie également entre les jours : l'autoconsommation est surestimée si on ne recharge en journée que le week-end.
- Les profils de consommation sont génériques, et le coût au-delà de 9 kWc est un ordre de grandeur.
- Les ombrières de parking ne sont pas traitées.

## Tests

```bash
cd outil && pytest            # modèle physique, segmentation, calepinage, tuiles
cd site && node --test        # simulation
```

## Licence

© 2026 loorisr. Le code et les données calculées sont sous licence [Creative Commons Attribution – Pas d'utilisation commerciale – Partage dans les mêmes conditions 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.fr) (CC BY-NC-SA 4.0). Texte complet : [`LICENSE`](LICENSE).

- **Vous pouvez** utiliser, copier, modifier et republier ce projet, en citant sa source et en signalant vos modifications.
- **Pas d'usage commercial.**
- **Une version modifiée que vous diffusez** doit l'être sous cette même licence. Merci d'en publier aussi le code source.

Les bibliothèques de `site/vendor/` et les données d'origine ci-dessous gardent leur propre licence.

## Sources des données

| Donnée | Producteur | Licence |
|---|---|---|
| LiDAR HD, BD TOPO®, RGE ALTI®, BD ALTI®, BD ORTHO®, Plan IGN | IGN | Licence Ouverte 2.0 |
| Rayonnement SARAH-3 | EUMETSAT CM SAF, via [Open-Meteo](https://open-meteo.com/) | CC BY 4.0 |
| Température MERRA-2 | NASA, via [POWER](https://power.larc.nasa.gov/) | Données publiques |
| Relief hors de France : [Copernicus DEM GLO-30](https://registry.opendata.aws/copernicus-dem/) | © DLR e.V. 2010-2014 et © Airbus Defence and Space GmbH 2014-2018, fourni par l'Union européenne et l'ESA dans le cadre de COPERNICUS ; tous droits réservés | Licence Copernicus DEM, usage gratuit avec mention |
| Contours des communes | geo.api.gouv.fr | Licence Ouverte 2.0 |
| Adresses | Base Adresse Nationale | Licence Ouverte 2.0 |
| Lien entre bâtiments et adresses | Référentiel national des bâtiments (RNB) | Licence Ouverte 2.0 |

L'API gratuite d'Open-Meteo est réservée aux usages non commerciaux. Elle ne sert qu'au calcul (dix requêtes par point climatique), jamais au site.
Les bibliothèques embarquées sont listées dans `site/vendor/LISEZMOI.md`.
