# Outils de législation et de réglementation : référence « telle que construite » (v0.5)

Ce document décrit ce qui a été construit (`lex360/legis/`, outils MCP, tests) et ce qui est connu comme impossible. Il remplace la proposition initiale. Sondes réalisées le 2026-12-06 sur un compte Lexis 360 réel. Pour le guide du développeur, voir [technique.md](technique.md) ; pour les endpoints, [api-lexis360.md](api-lexis360.md).

## 1. Ce qui a été construit

**Principe : l’appelant est un LLM.** Les outils prennent des champs structurés et résolvent le texte *à l’intérieur de l’appel* ; aucune recherche préalable, aucune citation à analyser. Une référence ambiguë ou introuvable renvoie un court tableau de candidats avec leur `id` (à rappeler avec `id=`). L’analyseur de citation libre n’existe que comme repli facultatif (`reference=`).

| Outil | Rôle |
|---|---|
| `lire_texte_legal` | article de code (courant ou à une `date`), article de loi/ordonnance/décret/arrêté/circulaire, fiche de convention collective ; annotations LexisNexis (`plan`, `tout`, `non`, `s3,s5`, mot-clé) ; pagination |
| `plan_texte` | table des matières paresseuse d’un code (élagage côté serveur, cache) ou d’un texte |
| `jurisprudence_citant` | décisions citant un article/texte : `juridiction`, `depuis`, `jusqua`, mot-clé `q`, pagination, tri |
| `doctrine_liee` | fascicules JurisClasseur / revues sur un article |
| `lister_codes` | les 77 libellés de codes + abréviations (aussi dans `guide`) |
| `lire_article_code` | alias **déprécié** → `lire_texte_legal(id=…)` (suppression prévue dans une prochaine version) |
| `arborescence_code` | **supprimé** (remplacé par `plan_texte`, qui corrige aussi l’id mal formé `LG_LG_…_0WJN_0WJN`) |

`rechercher` accepte désormais `CODES`, `LEGISLATION_FRANCAISE`, `JORF`, `CONVENTION_COLLECTIVE`. L’ancien mapping erroné `SOURCES_CODE → REVUES` de `search.py` est **corrigé à la source** : `SOURCES_CODE` devient `CODES` et `SOURCES_LEGISLATION` devient `LEGISLATION_FRANCAISE` (`TYPEDOC_ALIASES`, `resolve_typedoc` : seule table d’alias, commune à `rechercher` et `doctrine_liee`).

### Choix de conception

* **Codes** : `code` est une chaîne libre, non une énumération JSON (77 libellés × 4 outils gonfleraient le schéma de ~10 ko). Les libellés sont publiés par `lister_codes` et `guide`, les abréviations usuelles (`C. civ.`, `CPC`, `CSP`…) sont des alias, et une saisie approchée renvoie les libellés les plus proches. `nature` est en revanche une vraie énumération.
* **Table des codes** : issue de Lexis (agrégat `CODE` de `typeDoc=CODES`), instantané `lex360/data/codes.json` (77 codes avec leur id d’arbre `SLD-LEGITEXT…`), régénérable par `scripts/refresh_codes.py` (cache `~/.lex360/codes.json`). Un test live détecte toute dérive.
* **Résolution** : article de code = `search` filtré sur le libellé du code (`{"name":"code","values":[libellé]}`) puis vérification de `nomCode` + `numeroArticle` ; texte = `search` `LEGISLATION_FRANCAISE`, limité au jour puis à l’année du texte (lus dans la date ou le numéro ; sans cela, une loi ancienne est noyée parmi les textes récents qui la citent), et sans limite en dernier lieu, puis vérification de la nature, du numéro et de la date **propres au texte**, lus en tête de son titre (`titles.py` ; écarte les lois de ratification d’une ordonnance, qui citent son numéro) ; NOR = `search`, puis comparaison avec celui de `document.signatures` (`15#2016-02-10|TT_LORDO|JUSC1522466R`) ; id Légifrance (`LEGIARTI`, `LEGISCTA`, `JORFTEXT`, `LEGITEXT`) = mapping calculé vers l’id Lexis (`LG_SLD-…_0WJN`, `LG_FULLTNC-SLD-…_0Y6X`, `SLD-…`) ; convention collective = `search` `CONVENTION_COLLECTIVE`, IDCC lu dans `document.signatures` (`7#TT_LCCOLNAT|1486`).
* **Référence incertaine** : une recherche plein texte rend toujours quelque chose, donc un résultat qui contredit un des champs donnés n’est jamais rendu comme le texte demandé : la réponse liste des candidats. Un texte cité par sa seule date (« arrêté du 5 mai 2021 ») et trouvé en un seul exemplaire est rendu avec un avis d’anomalie, plusieurs textes de même nature pouvant être signés le même jour ; avec son objet (« relatif aux tarifs »), il est vérifié sur le titre. `code` l’emporte sur `nature`, `numero` et `nor`, et `id` sur `article`, avec un avis.
* **NOTA et tableaux** : la NOTA officielle d’un article (souvent ses conditions d’entrée en vigueur) est rendue après son texte (`**NOTA** : …`), et les tableaux (barème de l’art. L. 1235-3 C. trav.) en Markdown. Une NOTA présente dans la page mais non rendue est signalée.
* **Alinéas** : dans une partie des articles, Lexis les sépare par des `<br>` au sein d’un seul `<p>`. Chaque `<br>` du texte officiel vaut donc un paragraphe (`html_to_markdown(keep_breaks=True)`), pour que « al. 2 » reste repérable ; dans la doctrine, il ne fait que couper des lignes.
* **Version à venir** : une version dont la fin est connue mais future annonce la suivante, souvent déjà publiée. Une `date` postérieure à cette fin déclenche la recherche des versions, comme une date antérieure au début.
* **Article d’un texte non codifié dans `jurisprudence_citant`** : Lexis ne relie les décisions qu’au texte entier. L’article est cherché dans les mots de la décision (`"article 17 de la loi"`), de façon approchée, et la réponse le dit.
* **Numéros répétés dans un texte non codifié** : une annexe a souvent sa propre numérotation (l’arrêté du 30 mars 2021 approuvant le CCAG Travaux a deux articles 1 à 5). `split_articles` garde donc une liste, jamais un dictionnaire par numéro. `lire_texte_legal(article="1")` rend tous les articles de ce numéro, annoncés d’emblée puis titrés avec leur place (`### (2/2) Article 1 — Annexe › Chapitre 1ER : Généralités`) ; un numéro sans lettre rend de même `L. 12` et `R. 12`. Un bloc sans numéro (préambule d’une annexe) se lit par son intertitre (`article="Annexe"`). Le plan signale les deux cas et montre aussi les articles « hors intertitre ». Le niveau des intertitres vient de l’imbrication des `<div>` (vérifiée sur 13 textes, 2026-12-22).
* **Ce qui entoure les articles d’un texte non codifié** : ce qui précède le premier article et ce qui suit le dernier n’ont pas de marque chez Lexis. `split_articles` en fait des blocs sans numéro, nommés d’après leur contenu : « Notice », « Visas », « Considérants », « Formule de promulgation » (à défaut « Préambule ») au début ; « Signatures », « Travaux préparatoires », « Nota » à la fin. Un bloc qui en réunit plusieurs les cite tous (« Signatures et travaux préparatoires ») et se lit par son nom entier ou par un seul de ses éléments (`article="Travaux préparatoires"`) ; `article="Préambule"` lit toujours le bloc du début. Ils figurent au plan, pas dans le texte des articles. Le texte placé sous un intertitre sans article se lit par cet intertitre ; une fin non reconnue reste rattachée à ce qui la précède. `lire_texte(doc_id=…)` rend le texte entier, dans l’ordre.
* **Annotations** (apport propre de Lexis, au second rang derrière la doctrine JurisClasseur) : le HTML de `/api/document/records/{id}` embarque les annotations ; le JSON de liens en queue (~90 % du poids, 70 à 105 ko) est supprimé. Les annotations sont découpées en sections numérotées `s1…` (titres imbriqués) : le plan d’un article comme l’art. 700 CPC (29 700 car. d’annotations) tient en ~2,5 ko.
* **Sorties** : ~8 000 caractères par défaut, paginées (`page=`), ids réutilisables dans chaque ligne. Une page au-delà de la dernière renvoie « Page N inexistante : M pages au total » ; une page ne se termine jamais par un titre ou un en-tête de section (reporté en tête de la page suivante).
* **Caches** : HTML des 13 derniers documents en mémoire (LRU, 1 heure) ; arbre d’un code en mémoire (8 au plus, LRU, 7 jours) et sur disque dans `~/.lex360/cache/tree_*.json` (7 jours, 20 fichiers au plus, dossier 0700 et fichiers 0600, un ancien fichier 0644 étant ramené à 0600 à sa lecture ; ni lu ni écrit avec `LEX360_NO_CACHE` ; effacé par `effacer_donnees_locales(vider_cache=True)`) ; mémo des articles cités plus d’un million de fois (`/links` n’y répond jamais) plafonné à 1 000 articles. Un échec, lui, n’est jamais mémorisé. Le cache disque SQLite des réponses brutes ([technique.md](technique.md#cache-disque)) vient en dessous.
* **Rendu des articles annotés** : texte de l’article et annotations extraits avec un espace entre éléments (jamais de mots soudés) ; la mention de copyright de la DILA est écartée. Vérifié sur le corpus local de conversion (voir [technique.md](technique.md#corpus-local-de-conversion)).

## 2. Articles très cités : ce qui a été trouvé

CPC art. 700 (« frais irrépétibles ») est cité par une part énorme des décisions civiles ; le graphe `api-graph` derrière `/api/navigation/links/{id}` échoue pour lui à chaque appel (500 « Gateway Timeout » après ~2 s, `GraphTimeoutError` côté client). Les mesures par nombre de décisions citantes sont dans [technique.md](technique.md#articles-très-cités--le-graphe-de-citations-de-lexis) : échec systématique au-delà de 1,4 million (CPC 700, CPC 450), échec au premier appel puis succès entre ~170 000 et ~600 000 (CPC 455, 696…), pas d’échec observé en dessous (C. civ. 1240, C. trav. L. 1235-3).

Pistes testées pour reconstituer les versions sans `/links` :

| Piste | Résultat |
|---|---|
| métadonnées / `records` | pas de liste de versions ; `lnf-branchversion` (= `id-groupe`, 1re version) et `combining-id` seulement |
| `search typeDoc=CODES` | seule la version en vigueur est indexée |
| filtres `legiRefDe`, `combiningId`… | sans effet ou HTTP 500 (`FilterType` inconnu) ; `combining` de la requête = simple curseur de dédoublonnage |
| `legiRef` des décisions | hash par article (`refDe`), identique pour toutes les versions |
| arbre du code `/api/navigation/codes/…` | ne contient que les ids courants |
| autres endpoints du front (`/api/document/links`, `/api/graph/*`, `/api/document/synthese`) | 404/500 ; le front Lexis appelle le même `/links` et avale l’erreur (`catchError → []`) |
| **ids LEGIARTI consécutifs depuis la 1re version** | **fonctionne** pour les versions chargées en bloc (anciennes) ; `GET /api/document/metadata/{LG_SLD-LEGIARTI<n+k>_0WJN}` renvoie les dates exactes ; arrêt au premier id d’un autre article |
| `/links` en dernier recours | seulement si l’historique n’est pas complet ; pas appelé au-delà d’un million de décisions citantes ; un échec n’est pas mémorisé (panne passagère, ou calcul qui aboutit plus tard) |

Algorithme retenu (`collect_versions`) : version courante + sondage des ids consécutifs depuis `lnf-branchversion` (≤ 10 requêtes `metadata`) ; si la chaîne est continue jusqu’à la version courante, terminé ; sinon un essai de `/links`. `version_at(date)` choisit la version dont `début ≤ date < fin` ; une version sans date de fin connue s’arrête au début de la suivante, et la réponse le signale.

**Résultat du test CPC 700 au 2019-01-01 : dégradé, sans faux texte.** Versions retrouvées : 1976-07-30→1992-01-01 (`LEGIARTI000006411119`), 1992-01-01→2013-12-31 (`…120`) et la version courante (2022-02-27). La version 2014-01-01→2022-02-26, qui contient le 2019-01-01, a un id isolé non calculable et n’est ni cherchable ni listée par `/links` : l’outil affiche un avertissement explicite (« version non récupérable… à ne PAS utiliser comme texte applicable »), le trou `2013-12-31 → 2022-02-27`, l’id Légifrance de la version courante, et renvoie vers un MCP Légifrance. CPC 700 au 2005-01-01 est en revanche servi (version 1992-2013). C. civ. 1240 au 2015 et C. trav. L. 1235-3 / L. 1234-9 à des dates passées sont servis (sondage consécutif + `/links` quand il répond).

## 3. Benchmark (stdio MCP, bout en bout)

| Tâche | Appels d’outils | Appels HTTP | Résultat | Taille |
|---|---|---|---|---|
| C. civ. 1240 + annotations | 1 | 2 | OK | 0,8 ko |
| C. trav. L. 1234-9 au 2015-06-01 | 1 | ~8 | OK (version 2008-06-27→2017-09-24) | 1,1 ko |
| CPC 700 courant (+ plan des 48 sections d’annotations) | 1 | 2 | OK | 3,1 ko |
| CPC 700 au 2005-01-01 | 1 | ~8 | OK (version 1992-2013) | 1,4 ko |
| CPC 700 au 2019-01-01 | 1 | ~7 | **dégradé** (avertissement + renvoi Légifrance) | 4,0 ko |
| C. conso. plan → art. L. 212-1 | 4 | 3 | OK | 0,4 / 1,3 / 7 / 2,2 ko |
| Loi Sapin II art. 17 | 1 | 2 | OK (paginé) | 8 ko |
| Ord. 2016-131 art. 9 | 1 | 2 | OK | 1,1 ko |
| Décret 2019-1333 | 1 | 2 | OK (plan, 57 articles) | 1,0 ko |
| Cass. citant 1240 depuis 2024 | 1 | 2 | OK (≈ 750 décisions) | 1,3 ko |
| CPC 700 citant, filtré CA + « référé provision » | 1 | 2 | OK (174 décisions) | 1,2 ko |
| JurisClasseur sur L. 442-1 | 1 | 2 | OK | 2,1 ko |
| Convention collective IDCC 1486 | 1 | 2 | OK (fiche synthétique, paginée) | 8 ko |

## 4. Choix de conception notables

* Pas d’outil `trouver_texte` : la résolution est interne à chaque outil, un agent n’a pas à enchaîner une recherche et une lecture.
* `/links` n’est plus appelé pour les compteurs ni pour les décisions ; il n’est qu’un dernier recours pour les versions.
* Mot-clé `q` sur `jurisprudence_citant` (`q` + `legiFiltre` + tri par date fonctionnent ensemble) : c’est le moyen de fouiller les articles au-delà du plafond de 10 000.
* `lister_codes` ; `nature="convention collective"` couvre les conventions collectives.
* Les plages d’articles du plan viennent de `indice` dans l’arbre du code.

## 5. Impossible ou non obtenu

1. **Version à une date d’un article très cité dont l’id est isolé** (CPC 700 pour 2014-2022) : voir §2. Piste non explorée : balayage d’une plage d’ids autour d’un lot de consolidation connu (coûteux, non fiable).
2. **Historique des textes non codifiés** : seule la consolidation courante existe ; `date` y est ignorée avec un avertissement.
3. **Droit européen / international** : le type `SOURCES_LEGISLATIONEUROINTER` (ids `EU_…`) existe dans les résultats mais aucune valeur de filtre `typeDoc` n’a été trouvée ; non supporté (renvoi à EUR-Lex / Légifrance).
4. **Doctrine par `legiFiltre`** : sans effet ; `doctrine_liee` passe par la recherche plein texte (vérifiée sur `taxo.leg_refcited_article`), qui peut manquer des commentaires qui ne nomment pas l’article. Les documents qui citent l’article passent en tête par fenêtre de deux pages : la page paire montre le reste de la fenêtre lue par la page impaire précédente, donc aucun résultat n’est sauté.
5. **Conventions collectives** : résolution par IDCC et lecture de la fiche synthétique (`CC_SCC-…`) ; les textes intégraux et avenants (`CC_TCC-…`) se cherchent avec `rechercher(type_doc="CONVENTION_COLLECTIVE")` puis `lire_texte`.
6. `total` plafonné à 10 000 ; pas de pagination au-delà.
7. Les liens des annotations (JurisClasseur, décisions) sont du texte : leurs ids ne sont pas exposés ; `jurisprudence_citant` et `doctrine_liee` les complètent.

## 6. Quand renvoyer vers un MCP Légifrance

Version ancienne non récupérable (id Légifrance courant fourni dans la sortie), versions d’un texte non codifié, droit européen, travaux préparatoires, textes du JORF volumineux ou non consolidés. Lex360 apporte le JurisClasseur, les annotations et la jurisprudence citante ; Légifrance le texte officiel daté.

## 6 bis. Place des outils de législation dans la méthode de l’agent

Le guide (`guide`, prompt `guide_lexis360`, instructions du serveur) enseigne « JurisClasseur d’abord » pour une question de fond : fascicule (`rechercher(type_doc="DOCTRINE")` ou `doctrine_liee`), puis vérification de chaque texte cité dans sa version en vigueur avec `lire_texte_legal` (un fascicule peut précéder une réforme : comparer sa date, libellée « publié le » ou « mis à jour le » dans `rechercher` et « Date de publication » ou « Dernière mise à jour » dans `metadata_document`, à `historique=True`), puis jurisprudence (`jurisprudence_citant` avec `depuis` = date du fascicule), puis revues. Pour une question ciblée sur un article, `lire_texte_legal` reste le raccourci, suivi de `doctrine_liee` avant `jurisprudence_citant`.

## 7. Tests

`tests/test_23_mcp_legislation.py` (outils de législation appelés par MCP, rejeu de fixtures anonymes `tests/fixtures/`) ; `tests/test_11_legis.py` (briques : références, ids, alias, annotations, versions, plan, caches et droits des fichiers) ; `tests/test_29_mcp_live.py` (tâches du benchmark, jeton requis : voir [Lancer les tests live](technique.md#lancer-les-tests-live-sans-risque)) ; `tests/test_17_corpus.py` (articles annotés du corpus local, hors dépôt).
