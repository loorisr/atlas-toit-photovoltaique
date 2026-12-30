# Climat : obtenir SARAH-3 pour toute la France

Notes du 30 décembre 2026, pour reprendre plus tard. Rien n'est encore codé. Ce fichier détaille la partie climat de [PLAN-FRANCE.md](PLAN-FRANCE.md).

## En bref

- L'outil utilise le rayonnement du satellite **SARAH-3**, demandé point par point à l'API gratuite d'Open-Meteo.
- Pour la France, il manque environ 3 200 points : **25 jours** de quota.
- **Décision proposée :** télécharger une seule fois les fichiers officiels chez **CM SAF**, découpés sur la France. C'est gratuit, avec un compte.
- **Prochaine action :** créer le compte et commander un mois d'essai.

## Sources comparées

| Source | Données | Durée pour la France | Avis |
|---|---|---|---|
| **CM SAF**, fichiers SARAH-3 | Le satellite actuel, à la source, toutes les 30 minutes | Délai de préparation inconnu | **Premier choix** : découpable sur la France, sans quota par point |
| Data Store d'EUMETSAT, fichiers SARAH-3 | Les mêmes | 1,1 To à télécharger | Possible, mais chaque fichier couvre l'Europe et l'Afrique |
| PVGIS (Commission européenne) | SARAH-3, point par point | Quelques heures en théorie : 30 requêtes par seconde, sans compte | Plan B, indisponible jusqu'au 3 janvier inclus |
| Open-Meteo, API actuelle | SARAH-3, point par point | 12 à 25 jours | Plan C, sans rien changer |
| Copernicus CAMS | Autre calcul, aussi par satellite | 5 à 7 jours : 500 requêtes par jour, avec un compte | Les 8 premiers départements seraient moins comparables |
| Bucket AWS d'Open-Meteo | Modèles météo (ERA5, IFS, AROME…), pas de satellite | Quelques heures | **Non** : ERA5, le seul testé, se trompe en montagne |

Écart d'ERA5 avec le satellite, sur l'année 2021 :

| Lieu | Rayonnement total | Rayonnement direct |
|---|---|---|
| Paris | −1 % | +13 % |
| Marseille | −1 % | +8 % |
| Nice | −4 % | +4 % |
| Chambéry | −3 % | +5 % |
| **Chamonix** | **+14 %** | **+32 %** |

### Le quota d'Open-Meteo

10 000 appels gratuits par jour. Un point coûte 78 appels pour 10 ans, ou 52 sans le diffus, qui se déduit du total et du direct.

| Points à récupérer | Avec le diffus | Sans le diffus |
|---|---|---|
| 3 200, un jeu par département | 25 jours | 17 jours |
| 2 330, partagés entre départements voisins | 18 jours | 12 jours |

Le quota semble compté par adresse internet. Depuis un serveur partagé, il peut être déjà épuisé par d'autres : c'est arrivé pendant les tests. Lancer ces demandes depuis une connexion personnelle.

## Commander chez CM SAF

1. Créer un compte sur [wui.cmsaf.eu](https://wui.cmsaf.eu/safira/action/viewHome).
2. Ouvrir la [recherche de produits](https://wui.cmsaf.eu/safira/action/viewProduktSearch), rubrique « Surface radiation products ».
3. Commander un **mois d'essai** :

| Réglage | Valeur |
|---|---|
| Jeu de données | SARAH-3 (SARAH Edition 3, version 3.0) |
| Produits | **SIS** (rayonnement total) et **SID** (rayonnement direct horizontal) |
| Pas de temps | Valeurs instantanées toutes les 30 minutes, pas les moyennes par jour ou par mois |
| Période | 1er au 30 juin 2022 |
| Zone | Longitude −5,5 à 10, latitude 41 à 51,5 |
| Livraison | HTTPS ou SFTP |

4. Contrôler l'essai (voir plus bas).
5. Commander **2014 à 2023**, sans doute en deux fois. Jusqu'au 31 décembre 2020, les données sont dans la série définitive (CDR). Ensuite, elles sont dans la série prolongée (ICDR).

Compter 10 à 20 Go pour 10 ans (estimation). Ranger les fichiers dans `outil/cache/sarah3/`, que git ignore. **Ne pas les mettre dans un dépôt.**

**Pas vérifié :** le formulaire de commande est réservé aux inscrits. Le choix d'une région vient du manuel. La taille maximale d'une commande et le délai ne sont pas connus. En cas de question : contact.cmsaf@dwd.de.

### Autre porte : le Data Store d'EUMETSAT

À utiliser si CM SAF ne permet pas de découper la zone.

- Collection `EO:EUM:DAT:0863`, [fiche](https://data.eumetsat.int/data/map/EO:EUM:DAT:0863). Le catalogue se lit sans compte, le téléchargement en demande un, gratuit.
- Recherche : `https://api.eumetsat.int/data/search-products/1.0.0/os?format=json&pi=EO:EUM:DAT:0863&dtstart=…&dtend=…`
- Un fichier par jour et par produit : `SISin…` pèse 150 à 170 Mo, `SIDin…` 130 à 150 Mo. Vérifié pour 2014, 2018, 2021, 2023 et 2025.
- Limites avec un compte : 40 requêtes par seconde, 15 connexions, 10 To par jour.
- Outil officiel : `eumdac`. Télécharger un jour, découper la France, effacer, passer au suivant.
- Le découpage en ligne (Data Tailor) n'est pas confirmé pour SARAH-3.

## Format des fichiers

- NetCDF-4, un fichier par jour et par produit, avec toutes les demi-heures du jour.
- Grille régulière de 0,05°, soit environ 5 km. La France tient dans 310 × 210 cases.
- Valeurs en W/m². **Ce sont des mesures à un instant précis, pas des moyennes sur l'heure.**
- L'heure du fichier n'est pas exactement celle de l'observation : le satellite balaie la Terre. CM SAF fournit un fichier d'écart, « Acquisition time difference » (Products, puis Auxiliary Data).

## À coder plus tard

### 1. Une commande `climat`

Elle lit les fichiers NetCDF et écrit, pour chaque point, les mêmes fichiers que ceux d'Open-Meteo : `cache/climat/{lat:.2f}_{lon:.2f}_{annee}.json`. La fonction `rayonnement()` (`outil/cadastre_solaire/sources.py`) les trouve alors dans le cache, et **le reste de l'outil ne change pas**.

Contenu attendu : `{"hourly": {"time": […], "shortwave_radiation": […], "direct_radiation": […], "diffuse_radiation": […]}}`

- `time` : heure UTC de **fin** de l'heure moyennée. La valeur de 13:00 couvre 12:00 à 13:00.
- `shortwave_radiation` : SIS ; `direct_radiation` : SID ; `diffuse_radiation` : SIS − SID, jamais négatif.
- `null` si la mesure manque.

Compter environ 100 Mo par département (36 points en moyenne, 2,9 Mo par point).

### 2. Passer de la mesure instantanée à la moyenne horaire

1. Prendre l'heure réelle d'observation (heure du fichier plus écart d'acquisition).
2. Diviser la mesure par le sinus de la hauteur du soleil à cet instant. Il reste la transparence du ciel, qui varie lentement.
3. Interpoler cette transparence dans l'heure, puis la multiplier par la hauteur du soleil, minute par minute, et faire la moyenne.
4. Traiter à part le soleil rasant, où la division devient instable. `tables_horaires()` (`soleil.py`) ignore déjà le direct sous un sinus moyen de 0,03.

Une simple moyenne des deux mesures de l'heure est un bon premier essai : la garder si elle passe le contrôle.

### 3. Points climatiques

Rien à changer : sans quota, chaque département peut garder ses propres points, un par maille habitée de 15 km. Partager les points entre voisins ne sert que pour les plans B et C.

### 4. Mentions des sources

- `README.md` : tableau « Sources des données » et phrase sur l'API d'Open-Meteo.
- `site/index.html` : ligne « Rayonnement ».
- Le manuel demande d'afficher « copyright (année) EUMETSAT ». La [fiche officielle](https://wui.cmsaf.eu/safira/action/viewDoiDetails?acronym=SARAH_V003) indique une licence CC BY 4.0. Référence : `10.5676/EUM_SAF_CM/SARAH/V003`.

### Pièges

- **Changer de source ne relance pas le calcul.** L'empreinte des résultats (`Projet.__init__`, `__main__.py`) dépend des réglages et de `calcul.py`, `noyaux.py` et `soleil.py`, pas des données climatiques. Pour recalculer un département déjà fait, effacer son dossier `cache/resultats/<slug>/`.
- **À l'inverse, modifier `soleil.py` relance tout le calcul.** Mettre la conversion dans un nouveau fichier.
- **La température vient d'ailleurs** (NASA POWER, une requête par point) : ce changement ne la concerne pas.

## Contrôler les données

Valeurs de référence : SARAH-3 par l'API d'Open-Meteo, en kWh/m². Lire la case exacte indiquée, car l'API ne choisit pas toujours la plus proche.

| Lieu | Case (lat, lon) | Total 2022 | Direct 2022 | Total juin 2022 | Direct juin 2022 |
|---|---|---|---|---|---|
| Chambéry | 45,55 ; 5,90 | 1554 | 1019 | 202,5 | 135,8 |
| Paris | 48,85 ; 2,35 | 1342 | 783 | 191,4 | 117,5 |
| Marseille | 43,30 ; 5,40 | 1711 | 1166 | 226,8 | 159,8 |
| Nice | 43,70 ; 7,25 | 1662 | 1113 | 218,6 | 152,5 |
| Lyon | 45,75 ; 4,85 | 1516 | 968 | 198,7 | 133,4 |
| Bourg-en-Bresse | 46,20 ; 5,25 | 1482 | 936 | 194,8 | 128,1 |
| Annecy | 45,90 ; 6,10 | 1518 | 987 | 196,3 | 129,5 |
| Chamonix | 45,90 ; 6,85 | 1416 | 864 | 167,8 | 85,6 |
| Val-d'Isère | 45,45 ; 6,95 | 1559 | 1026 | 198,9 | 126,2 |
| Saint-Étienne-de-Tinée | 44,20 ; 6,90 | 1585 | 1000 | 208,1 | 134,2 |

Le climat est accepté si (seuils proposés) :

- [ ] le total est à moins de 2 % de la référence dans les 10 lieux ;
- [ ] le direct est à moins de 4 % ;
- [ ] le profil d'une journée claire est centré sur la même heure, sans décalage de 30 minutes ;
- [ ] il n'y a pas de trou dans l'année ;
- [ ] un département déjà en ligne, recalculé avec ces données, garde le même ensoleillement de référence à 2 % près.

## Si CM SAF ne convient pas

1. **PVGIS**, à partir du 4 janvier : `https://re.jrc.ec.europa.eu/api/v5_3/seriescalc` avec `raddatabase=PVGIS-SARAH3`, `startyear=2014`, `endyear=2023`, `components=1`, `angle=0`, `usehorizon=0`, `outputformat=json`. Vérifier d'abord si ses valeurs sont des moyennes ou des mesures instantanées, avec le même contrôle.
2. **Open-Meteo**, sans demander le diffus, depuis une connexion personnelle.

## D'où viennent ces informations

- Testé le 30 décembre 2026 : catalogue et tailles du Data Store, coût d'Open-Meteo (lu dans ses réponses), ERA5 dans le bucket AWS, valeurs de référence, indisponibilité de PVGIS.
- Lu sans être testé : [manuel de SARAH-3](https://www.geo.uni-hamburg.de/en/service/icdc/data/land/docs-land/saf-cm-dwd-pum-meteosat-hel-sarah-3-3.pdf), [guide du Data Store](https://user.eumetsat.int/resources/user-guides/data-store-detailed-guide), [limites de PVGIS](https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis/getting-started-pvgis/api-non-interactive-service_en), [limites de CAMS](https://forum.ecmwf.int/t/cams-solar-radiation-timeseries-new-data-availability-and-request-limits-on-ads/14735).
