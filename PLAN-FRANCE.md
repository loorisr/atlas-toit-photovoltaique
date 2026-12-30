# Plan : couvrir toute la France

État au 30 décembre 2026. Périmètre : la métropole et la Corse, soit 96 départements. L'outre-mer est exclu, car l'outil calcule en Lambert 93.

## En bref

- **Fait :** 8 départements, 3,2 millions de toits, 16 % de la population.
- **Reste :** 88 départements, environ 31,6 millions de toits.
- **Prêts à calculer :** 75 départements. Les 13 autres attendent la fin du relevé LiDAR HD de l'IGN.
- **Calcul :** environ 175 heures de machine, soit 7 à 8 jours en continu.
- **Stockage final :** environ 29 Go, moins de 0,50 € par mois.
- **À régler avant tout :** l'outil doit apprendre à effacer les relevés au fil du calcul. La recherche d'adresse, qui serait tombée en panne au 11e département, est corrigée.

## Ce qui bloque aujourd'hui

| | Problème | Constat | Solution |
|---|---|---|---|
| 1 | **Recherche d'adresse** : réglé | Le service de l'IGN refuse plus de 10 départements par requête | Le site interroge les 10 départements les plus proches et toute la France, puis réunit les réponses. Testé avec 8, 30 et 96 départements |
| 2 | **Disque** | La Savoie seule remplit 42 Go de cache | Effacer chaque relevé dès que sa dalle est calculée |
| 3 | **Dépôt git des données** | `atlas-toit-donnees` pèse 4,2 Go. GitHub conseille 10 Go au plus et refuse les envois de plus de 2 Go | Envoyer de l'outil vers Scaleway, sans passer par git |
| 4 | **Quota climat** | Open-Meteo compte 78 appels par point climatique (10 ans d'heures), pour 10 000 gratuits par jour | Télécharger une seule fois les fichiers SARAH-3 officiels, découpés sur la France |
| 5 | **LiDAR HD incomplet** | 13 départements ont des trous (liste plus bas) | Les traiter en dernier |

## Étape 1 : préparer le site

1. ~~Corriger la recherche d'adresse~~ : fait.
2. **Créer une page d'accueil France.** Aujourd'hui, le site ouvre la Savoie par défaut. Il faut une carte des départements cliquable, avec les totaux nationaux, tirée d'un petit fichier `france.json`.
3. **Remplacer la liste de liens « Ailleurs »**, illisible avec 96 noms, par cette carte et une liste déroulante.
4. **Afficher les départements à venir** en gris, avec la raison : « relevé de l'IGN pas encore publié ».

Chaque département garde sa propre carte. Une carte continue, sans coupure aux limites, serait plus agréable mais demande de charger plusieurs territoires à la fois : à envisager après.

## Étape 2 : préparer l'outil

1. **Calcul au fil de l'eau** : télécharger une dalle, la calculer, l'effacer. Le disque nécessaire doit rester sous 10 Go.
2. **Reprise** : un calcul interrompu repart de la dernière dalle terminée, même sur une autre machine. Les résultats intermédiaires sont donc mis à l'abri régulièrement.
3. **Climat à part** : une commande qui récupère tous les points manquants, une fois pour toutes.
4. **Envoi direct vers Scaleway**, dans un dossier daté (`gironde/2027-01/`). Le site ne bascule qu'une fois le dossier complet, en changeant une ligne de `territoires.json`. Plus de moment où la carte et les fiches ne correspondent pas, et retour en arrière immédiat.
5. **Contrôle automatique avant publication** (voir plus bas).
6. **Générer les 88 fichiers `.toml` et les lignes de `territoires.json`** au lieu de les écrire à la main.

Le dépôt `atlas-toit-donnees` ne garde alors que les réglages et l'historique des envois. Il n'y aura plus de seconde copie des données, mais un département perdu se recalcule en 2 heures en moyenne.

### Le climat, à lancer en premier

Il manque environ 2 330 points, si les départements voisins partagent les leurs (3 200 sinon). Sources comparées le 30 décembre :

| Source | Données | Durée pour la France | Avis |
|---|---|---|---|
| **Fichiers SARAH-3 officiels**, commandés chez CM SAF | Le satellite utilisé aujourd'hui, à la source, toutes les 30 minutes | Une commande ou deux, délai de préparation inconnu | **Premier choix** : gratuit, découpable sur la France, sans quota par point |
| PVGIS (Commission européenne) | SARAH-3, point par point | Quelques heures en théorie : 30 requêtes par seconde, sans compte | Plan B, indisponible jusqu'au 3 janvier inclus |
| Open-Meteo, API actuelle | SARAH-3, point par point | 18 jours, ou 12 sans demander le diffus | Plan C, sans rien changer d'autre |
| Copernicus CAMS | Autre calcul, aussi par satellite | Environ 5 jours : 500 requêtes par jour, avec un compte | Possible, mais les 8 premiers départements seraient moins comparables |
| Bucket AWS d'Open-Meteo | Pas de satellite, seulement des modèles météo (ERA5, IFS, AROME…) | Quelques heures | **Non** : ERA5, le seul testé, se trompe en montagne |

**Obtenir SARAH-3 à la source**, deux portes officielles et gratuites, avec un compte :

- **[CM SAF](https://wui.cmsaf.eu/safira/action/viewProduktSearch)** : on choisit les produits SIS (global) et SID (direct), les années 2014 à 2023 et la zone. Pour la France seule, compter 10 à 20 Go (estimation).
- **[Data Store d'EUMETSAT](https://data.eumetsat.int/data/map/EO:EUM:DAT:0863)** : téléchargement par programme, 10 To par jour au plus. Mais chaque fichier couvre l'Europe et l'Afrique : 1,1 To pour 10 ans, à découper soi-même.

Ces fichiers donnent des mesures à un instant précis, pas des moyennes sur l'heure : l'outil devra faire la conversion. Mention obligatoire : « copyright (année) EUMETSAT ».

**Pourquoi pas le bucket AWS :** ERA5 découpe la France en mailles de 25 km environ. Écart avec le satellite sur l'année 2021 :

| Lieu | Rayonnement total | Rayonnement direct |
|---|---|---|
| Paris | −1 % | +13 % |
| Marseille | −1 % | +8 % |
| Nice | −4 % | +4 % |
| Chambéry | −3 % | +5 % |
| **Chamonix** | **+14 %** | **+32 %** |

**Avant de changer de source**, comparer 10 points déjà calculés, dont 3 en montagne : l'écart annuel doit rester sous 2 %.

**Avec Open-Meteo**, le diffus se déduit du total et du direct : ne plus le demander économise un tiers du quota. Le lancer depuis une connexion personnelle : le quota semble compté par adresse, et celle d'un serveur partagé peut être déjà épuisée par d'autres.

## Étape 3 : choisir où calculer

| | GitHub Actions | Serveur loué |
|---|---|---|
| Coût | Gratuit, car le dépôt est public | À chiffrer, pour une à deux semaines |
| Machine | 4 cœurs, 16 Go de mémoire, 14 Go de disque | Au choix |
| Limite | 6 heures par tâche | Aucune |
| Gironde, le plus grand département | environ 3 h 30 | environ 3 h 30 |

**Recommandation : GitHub Actions**, une tâche par département, deux à la fois au plus. Le serveur loué reste la solution de repli.
Avant de commencer, relire les conditions d'usage de GitHub Actions, qui réservent ces machines à ce qui touche au projet du dépôt.

### Ménager l'IGN

C'est le téléchargement qui fixe la durée, pas le calcul. Mesuré le 30 décembre :

| Téléchargements en parallèle | Dalles de 1 km² par seconde |
|---|---|
| 1 | 0,2 |
| 2 | 0,35 |
| 4 | 0,57 |
| 8 | 0,89, avec 2 échecs sur 40 |

Une dalle pèse 24,6 Mo : la France représente donc jusqu'à **12,6 To** demandés à un service public gratuit.
**Écrire à l'IGN avant l'étape 5**, pour prévenir et demander s'il existe une livraison en masse. Rester à 8 téléchargements en tout, toutes machines confondues.

## Étape 4 : pilote

Trois départements, choisis pour leurs difficultés (environ 5 heures) :

- **Territoire de Belfort (90)** : le plus petit, frontalier. Il valide toute la chaîne.
- **Corse-du-Sud (2A)** : code avec une lettre, île, relief.
- **Gironde (33)** : le plus grand, pour vérifier la limite de 6 heures et le disque.

**On continue seulement si** les trois passent les contrôles sans intervention, si le disque reste sous 10 Go et si la durée est conforme à l'estimation.

## Étape 5 : calculer par vagues

Par population, pour être utile au plus grand nombre le plus tôt possible.

| Vague | Départements | Toits | Calcul | Stockage | Population couverte ensuite |
|---|---|---|---|---|---|
| Déjà en ligne | 8 | 3,2 M | – | 2,7 Go | 16 % |
| Pilote | 3 | 1,1 M | 5 h | 0,9 Go | 19 % |
| 1 | 24 | 11,8 M | 42 h | 9,8 Go | 57 % |
| 2 | 48 | 13,2 M | 101 h | 11,0 Go | 83 % |
| 3, après l'IGN | 13 | 5,6 M | 26 h | 4,7 Go | 100 % |
| **Total** | **96** | **34,9 M** | **174 h** | **29 Go** | |

- **Vague 1 :** 93, 92, 94, 95, 44, 31, 62, 76, 34, 67, 83, 57, 29, 49, 60, 42, 30, 68, 54, 85, 14, 64, 45, 17
- **Vague 2 :** 63, 37, 27, 84, 72, 80, 51, 71, 25, 21, 26, 50, 66, 86, 40, 24, 81, 11, 79, 88, 16, 07, 47, 03, 41, 10, 53, 18, 12, 61, 08, 82, 39, 19, 70, 65, 43, 36, 32, 2B, 55, 46, 52, 04, 09, 15, 05, 48

### Vague 3 : les départements en attente

Part des communes testées où le relevé répond, au 30 décembre 2026 :

| Département | Couvert | Département | Couvert |
|---|---|---|---|
| Morbihan (56) | 29 % | Seine-et-Marne (77) | 73 % |
| Creuse (23) | 49 % | Aisne (02) | 76 % |
| Haute-Vienne (87) | 62 % | Yvelines (78) | 83 % |
| Nord (59) | 64 % | Essonne (91) | 83 % |
| Eure-et-Loir (28) | 71 % | Yonne (89) | 87 % |
| Nièvre (58) | 71 % | Ille-et-Vilaine (35) | 92 % |
| Côtes-d'Armor (22) | 73 % | | |

L'IGN vise la fin de 2026 pour terminer. **Refaire ce test chaque mois**, et lancer un département dès qu'il dépasse 98 %.
Le test porte sur 45 communes par département (12 pour 35, 78 et 91) : un petit trou peut encore se cacher ailleurs. Le contrôle ci-dessous le repérera.

## Contrôles avant chaque mise en ligne

Un département n'est publié que si tout est vrai :

- [ ] Toits publiés : entre 60 et 90 % des bâtiments de la BD TOPO (de 63 à 87 % pour les 8 premiers).
- [ ] Moins de 2 % de bâtiments sans relevé laser (0,03 % au plus pour les 8 premiers).
- [ ] Au moins 90 % de bâtiments mesurés (de 92 à 97 % pour les 8 premiers).
- [ ] Chaque commune a au moins un toit, et le total des communes est égal à celui du département.
- [ ] L'ensoleillement de référence est proche de celui des départements voisins.
- [ ] Chaque bâtiment de la carte a sa fiche.
- [ ] Un toit s'ouvre dans un navigateur, sans erreur, après une recherche d'adresse.

## Coûts

| Poste | Estimation |
|---|---|
| Calcul | 0 € avec GitHub Actions |
| Stockage Scaleway, 29 Go | environ 0,35 € par mois |
| Trafic, jusqu'à 46 000 visites par mois | 0 € (75 Go gratuits) |
| Trafic, 500 000 visites par mois | environ 7 € par mois |

Une visite est comptée à 1,6 Mo (promenade dans Chambéry). Les prix de Scaleway viennent de résultats de recherche : à comparer avec une facture.

**Autre limite :** GitHub Pages prévoit 100 Go de trafic par mois. La page pèse 0,5 Mo, soit environ 200 000 nouveaux visiteurs par mois. Au-delà, il faudra la déplacer, par exemple chez Cloudflare.

## Risques

| Risque | Parade |
|---|---|
| L'IGN limite ou bloque les téléchargements | Prévenir avant, ralentir, reprise automatique |
| Les fichiers SARAH-3 ne conviennent pas | PVGIS, sinon Open-Meteo en 12 à 18 jours |
| L'IGN termine le LiDAR HD en retard | La vague 3 ne bloque pas les autres |
| Erreur découverte après publication | Dossiers datés : revenir à la version précédente |
| Facture en cas d'abus ou de succès soudain | Alerte de budget Scaleway ; passage à Cloudflare R2, sans frais de trafic |
| Données qui vieillissent | Recalculer un département quand l'IGN met à jour son relevé ; relire `economie.json` chaque année |

## Décisions à prendre

1. **Que veut dire « très approprié » à l'échelle du pays ?** Aujourd'hui, un toit est comparé au meilleur toit possible *de son département* : 1 464 kWh/m² à Paris, 2 000 à Marseille. Un même classement cache donc des productions différentes.
   *Recommandation : garder ce principe, l'expliquer sur la page France, et ne comparer les départements qu'en kWh.*
2. **Publier les départements incomplets ?** *Recommandation : non, attendre 98 %.*
3. **GitHub Actions ou serveur loué ?** *Recommandation : GitHub Actions.*
4. **Prévenir l'IGN ?** *Recommandation : oui, avant la vague 1.*

## Ordre de marche

1. ~~Corriger la recherche d'adresse~~ : fait.
2. Créer le compte CM SAF et commander SARAH-3 sur la France.
3. Écrire à l'IGN.
4. Adapter l'outil (étape 2), puis la page France (étape 1).
5. Pilote, puis vagues 1 et 2.
6. Vague 3, au rythme des publications de l'IGN.

## D'où viennent ces chiffres

- **Toits :** 49,6 millions de bâtiments comptés dans la BD TOPO, département par département, multipliés par la part publiée dans les 8 premiers (70 %).
- **Durée :** 2 950 km² par heure, d'après l'enchaînement du Rhône, des Alpes-Maritimes, des Bouches-du-Rhône et de Paris. Selon la méthode, le total va de 85 à 175 heures ; le plan retient la valeur prudente.
- **Stockage :** 836 octets par toit, moyenne des 8 départements en ligne.
- **Climat :** coût lu dans les réponses d'Open-Meteo (78,3 appels pour 10 ans et 3 variables, 52,2 pour 2). ERA5 lu directement dans le bucket AWS. Limites de [PVGIS](https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis/getting-started-pvgis/api-non-interactive-service_en) et de [CAMS](https://forum.ecmwf.int/t/cams-solar-radiation-timeseries-new-data-availability-and-request-limits-on-ads/14735) lues sur leurs sites, pas testées. SARAH-3 : tailles et années lues dans le catalogue d'EUMETSAT, conditions dans le [manuel](https://www.geo.uni-hamburg.de/en/service/icdc/data/land/docs-land/saf-cm-dwd-pum-meteosat-hel-sarah-3-3.pdf) ; le formulaire de commande, réservé aux inscrits, n'a pas été vu.
- **LiDAR HD :** interrogation directe du service utilisé par l'outil, sur 1 471 communes.
- **Limites des services :** [GitHub Actions](https://docs.github.com/en/actions/reference/limits), [machines GitHub](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [dépôts GitHub](https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits), [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits), [Open-Meteo](https://open-meteo.com/en/pricing), [Scaleway](https://www.scaleway.com/en/pricing/storage/).
