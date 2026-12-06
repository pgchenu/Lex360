# Refonte « législation et réglementation » de Lex360 (MCP)

Statut : investigation + prototype (aucune modification du dépôt). Date des sondes : 2026-12-06, ~115 requêtes live.
Prototype : `lx.py` (helper curl_cffi brut + cache disque + compteur), `legis.py` (parseur, résolution, versions, plan, JP, doctrine), `bench.py` (10 tâches), `p*.py`/`t*.py` (sondes), `bench_outputs.json` (sorties complètes), `bench_results.json`, `code_buckets.json` (78 codes issus de Lexis), `conso_tree.json`, `art1240.html`, `sapin2.html`.
Ces fichiers sont dans `/tmp/claude-1000/-home-pgche-Lex360/535c0966-9c96-4938-8506-224c965ea2e2/scratchpad/legis/`. Le JWT n'est jamais écrit ni affiché (lu depuis le fichier à chaque requête).

---------------------------------------------------------------------------------------------------

## 1. Constats sur l'API (endpoints et paramètres exacts)

### 1.1 Identifiants : les ids Lexis EMBARQUENT les ids Légifrance (mapping calculable, vérifié)
| Objet | id Lexis | Contenu |
|---|---|---|
| Article de code (une version) | `LG_SLD-LEGIARTI000032041571_0WJN` | `LEGIARTI…` Légifrance de **cette version** |
| Section de code (Livre/Titre/Chapitre) | `LG_SLD-LEGISCTA000032227021_0WJN` | `LEGISCTA…` |
| Code (arbre) | `SLD-LEGITEXT000006069565` (sans `LG_`, sans suffixe) | `LEGITEXT…` du code |
| Texte non codifié (loi, ord., décret, arrêté, circ.) | `LG_FULLTNC-SLD-JORFTEXT000033558528_0Y6X` | `JORFTEXT…` du JO d'origine |
| Convention collective | `CC_SCC-301800_0_0QCZ` | fiche synthétique ; accords `CC_TCC-…` |
| JO (numéro / document JORF brut) | `JF_JOSM-20260280_0KT2`, `JF_JOCU-596814_0KT2` | |

* `lexis_id_from_legi()` : `LEGIARTI|LEGISCTA` -> `LG_SLD-{id}_0WJN`, `JORFTEXT` -> `LG_FULLTNC-SLD-{id}_0Y6X`, `LEGITEXT` (code) -> `SLD-{id}`. Vérifié : `GET /api/document/metadata/LG_SLD-LEGIARTI000006437044_0WJN` (ancienne version de l'art. 1240, jamais vue dans une recherche) répond 200. Le sens inverse est une simple extraction regex (`legi_of()`).
* Limite : `LEGITEXT` d'un texte non codifié (ex. `kid` = `SLD-LEGITEXT000033561874` pour Sapin II) n'est PAS l'id du document `FULLTNC` (qui porte le JORFTEXT). Donner à l'agent des JORFTEXT.
* Conséquence : `LG_LG_…_0WJN_0WJN` (id mal formé de l'ancien `arborescence_code`) fait répondre `/links` en `200 []` (silencieux) : le bug vient de notre formatage, pas de Lexis.

### 1.2 Recherche : `POST /api/recherche//search` — filtres utiles pour la législation
Corps standard (voir docs). Découvertes (testées) :

| Filtre `{"name":"typeDoc","values":[X]}` | Résultat |
|---|---|
| `CODES` | articles et sections de codes (type de hit `SOURCES_CODE`) — **le « LEGISLATION filter » qui manquait** |
| `LEGISLATION_FRANCAISE` | lois, LO, ordonnances, décrets, arrêtés, circulaires... (hit `SOURCES_LEGISLATION`, id `LG_FULLTNC-…`) |
| `CONVENTION_COLLECTIVE` | `SOURCES_CONVCOLL` (1638 docs : fiches synthétiques + textes) |
| `JORF` | documents bruts du JO (`JF_JOCU…`, sommaires `JF_JOSM…`), non consolidés (avis, nominations...) |
| `PUBLICATION_OFFICIELLE`, `JURISPRUDENCE`, `DOCTRINE`, `REVUES`, `FORMULE`, `FICHES_PRATIQUES`, `ACTUALITIES` | déjà connus |
| `SOURCES_CODE`, `SOURCES_LEGISLATION`, `SOURCES_CONVCOLL`, `LEGISLATION`... | HTTP 500 « No enum constant …DocumentType.X » (ce sont des codes d'**agrégation**, pas des valeurs de filtre) |
| législation européenne/internationale (`SOURCES_LEGISLATIONEUROINTER` à l'agrégation) | **valeur de filtre introuvable** (11 variantes testées, toutes 500). Voir §7. |

* Les noms de filtre **inconnus sont ignorés en silence** (total inchangé) ; un nom d'enum inconnu renvoie 500 `FilterType.X`. Un filtre valide mais avec une valeur de mauvais format renvoie `total: 0`.
* `classeJuridiction` : valeurs = **libellés** (`"Cour de cassation"`, pas `CJ_IJCASS`). Les facettes de `/aggregate` donnent label+code ; seul le label filtre.
* `legiFiltre` + `typeDoc=JURISPRUDENCE` : **décisions citant un article** (id Lexis de la version courante). Pagination `offset`/`size`, tri `DOCUMENT_DATE`, bornes de date `from`/`to` (ms epoch, sur la date de la décision). `total` exact en dessous de 10 000 (ex. 554 arrêts Cass. citant C. civ. 1240 depuis 2024-12-06). `legiFiltre` n'a **aucun effet sur la doctrine** (testé : fascicules/revues non filtrés) ; `legiRefDe` idem.
* Tri `DOCUMENT_DATE` + `from` fonctionnent aussi sur `LEGISLATION_FRANCAISE` : les textes de la veille (arrêtés du 1er-2 déc. 2026) sont indexés.
* Syntaxe de requête : `(a) :titre` est une erreur de parsing 400 ; guillemets = expression exacte ; `ET/OU/SAUF` documentés.

### 1.3 Résolution par numéro / NOR / date — ce qui marche
| Entrée | Requête | Résultat |
|---|---|---|
| NOR (`ECFM1605542L`) | `q=<NOR>` (même sans filtre) | **rang 1, unique** : Sapin II. Le NOR est aussi dans les `<meta name="nor">` du document |
| Numéro de texte | `q="décret n° 2019-1333"` + filtre `LEGISLATION_FRANCAISE` | rang 1 = bon texte pour le décret ; pour une ordonnance le rang 1 est la loi de ratification (« ratifiant l'ordonnance n° 2016-131 ») : **re-ranker sur le titre** (commence par la nature + `n° <num>`) (implémenté dans `resolve_text`) |
| Sans filtre | `q="loi 2016-1691"` | rang 2, bruité ; le filtre est nécessaire |
| Article de code | `q="<libellé du code> <art.>"` + filtre `CODES` | exact au rang 1 pour L. 1234-9, 700, L. 442-1, L. 212-1, 1240 ; on **vérifie** `legislation.nomCode` + `legislation.numeroArticle` du hit |
| Arrêté (pas de numéro) | `q="arrêté du 8 octobre 2020 …"` + `LEGISLATION_FRANCAISE` | titres du type « Arrêté du 8 octobre 2020 … » ; à re-ranker avec date + mots du titre |
| `LEGITEXT… L. 1234-9` | marche aussi (champ `ror` contient `LEGITEXT000006070721 L. 1240`) | alternative sans libellé |

Champs de hit exploitables (`hit.source.legislation`) : `type` (ARTICLE|SECTION|…), `nomCode` (`NC_CCIVIL`), `nomCodeLabel`, `tocId` (`SLD-LEGITEXT…`), `numeroArticle` (`L. 1234-9`, `700`), `labelArticle` (`C. civ., art. 1240`), `statutJuridique` (`EJL_EJVIGUEUR`, `EJL_EJMODIF`, `EJL_EJVAT` = en vigueur à terme…), `dateDebutValidite`, `dateFinValidite` (ms ; ~3.2e13 = « sans fin »), `isCommented`, `refDe`/`idRefDe`. Pour un FULLTNC : `statutJuridique` + `dateDebutValidite` (entrée en vigueur de la dernière consolidation) ; pas de `nomCode`.
`document.ror` = ~120 variantes de citation (« D 1240 C.civ », « L. ord. 09/12/2016 2016-1691 »…) : c'est la raison pour laquelle la recherche libre marche.
Seule la **tête de chaîne** (version en vigueur / dernière) est indexée ; les anciennes versions ne sont ni cherchables ni trouvables par `LEGIARTI`.

### 1.4 Table des codes : construite depuis Lexis (1 appel)
`POST /api/recherche//aggregate` avec `filters=[typeDoc=CODES]`, `aggregations=["CODE"]`, `size=0` renvoie **78 buckets** `{key: libellé, code: NC_…, count}` (fichier `code_buckets.json`). Le `tocId` (SLD-LEGITEXT) se lit à la volée sur n'importe quel hit (`legislation.tocId`) ; pas besoin de table LEGITEXT en dur. Les seules données écrites à la main sont les **abréviations** (~50 : `C. civ.`, `CPC`, `CSP`, `CGI`, `LPF`…), cf. `ABBR` dans `legis.py` ; un test d'intégration vérifie que chaque `NC_` de l'abréviation existe dans l'agrégat. (Le MCP Légifrance liste 77 codes par nom mais ne fournit pas les LEGITEXT : inutile pour cela.) Artefacts : `NC_` à ignorer : `NC_` (bucket vide), `NC_CFORET` (ancien).

### 1.5 Lecture d'un article de code : `GET /api/document/records/{LG_SLD-LEGIARTI…_0WJN}` (SSE)
* Contenu : bandeau (`div.enteteCodeCommentes`: « Version en vigueur du 27 juin 2008 au 24 septembre 2017 », « Modifié par … art. 4 »), texte (`div.articleBlock`), « Lien(s) relatif(s) » (Codifié par / Anciens textes / Nouveaux textes), bloc **`div.annotationBlock`** (« Annotations LexisNexis », date de mise à jour, plan `h2.titleLvl1/2/5`, jurisprudence citée en clair avec n° de pourvoi/JurisData — sans ids), et en **queue** (après `</html>`) un JSON de ~70-105 ko (liens `srvrLnk` résolus) : **à supprimer** ; il représente 90 % des 76-185 ko actuels.
* Les annotations sont donc **embarquées**, pas dans un endpoint séparé. Taille très variable : 243 car. (C. civ. 1240 : un « NB »), 28 000 car. (CPC 700, 48 titres). L. 442-1 (version août 2026) : pas d'annotation. D'où l'idée « plan des annotations d'abord, section à la demande » (prototype `md_article(ann_mode=plan|tout)`).
* Métadonnées utiles dans `<meta>` : `id-groupe` / `lnf-branchversion` (LEGIARTI de la 1re version), `combining-id`, `combining-label` (`01/10/2016 (en vigueur)`), `lnf-hasotherversion`, `article-number`, `lnf-toc-id`. Pour un texte : `nor`, `lnf-appellation` (« loi Sapin 2 »), `id-groupe` = JORFTEXT.
* `GET /api/document/metadata/{id}` : `legislation.dateDebutValidite/dateFinValidite/statutJuridique` pour **n'importe quelle version** (aussi anciennes).
* Observé une fois : un `records` a renvoyé un corps vide/non exploitable (le décret 2019-1333, 1re tentative) puis OK : prévoir 1 retry.

### 1.6 Versions d'un article : `GET /api/navigation/links/{id}?jp=false`, section `qualif: "COMBINING"` (« Autre(s) version(s) »)
* Liste **toutes les autres versions** avec `docId`, `date` (= `dateDebutValidite`, ms) et `metas.legislation.statutJuridique`. On en déduit les intervalles : fin(i) = début(i+1). Vérifié : 1240 (2 versions : 1804-03-21 → 2016-10-01 → en vigueur), L. 1234-9 (3 : 2008-05-01, 2008-06-27, 2017-09-24), L. 442-1 (14 versions de 2000 à 2026-08-20).
* **Texte à une date** = `records` de la version dont `début ≤ date < fin` (lecture OK, banderole confirmant « du 27 juin 2008 au 24 septembre 2017 » pour le 2015-06-01). Il n'y a pas de paramètre `date=` sur un endpoint ; la sélection se fait côté client.
* **Échec** : `/links` fait un appel graphe interne (`Client 'http://api-graph:8080': Gateway Timeout`, HTTP 500 en ~2,7 s) pour les articles très cités. CPC 700 : 500 sur 6 essais sur 6 (jp=true/false, id de la 1re version idem, car le graphe est partagé par `combiningId`). L. 442-1 : 500 puis 200 (non déterministe), `jp=false` plus léger (0,7 s) que `jp=true` (222 ko, 5,5 s). `POST /api/navigation/links` avec `qualifications:["COMBINING"]` ne remplace pas (renvoie `{}`), `["CITATION"]` fait la même erreur.
* Donc : **CPC art. 700 au 2019-01-01 est irréalisable via Lexis** à ce jour (la version en vigueur en 2019 n'est pas atteignable : id inconnu, non cherchable, `/links` en timeout). On renvoie la version courante + avertissement explicite + pointeur vers Légifrance.
* Textes non codifiés : pas de version par article. Le document est la **consolidation courante** (`combining-label: 01/12/2025 (en vigueur)`) ; `COMBINING` renvoie seulement le JO d'origine (`JF_JOCU-274858_0KT2`). Pas d'historique daté pour ces textes.

### 1.7 Structure
* **Codes** : `GET /api/navigation/codes/SLD-LEGITEXT…` (430 ko pour le C. conso., 2 948 nœuds, 1 appel). Racines : `Partie législative nouvelle`, `Partie réglementaire nouvelle`. Nœud = `{title, doc_id_stable, indice, children}` ; pour une section, `indice` = [premier article, dernier article] (`{doc_id_stable, title}`), très utile pour afficher « [L. 211-1 → L. 253-2] ». **Aucun endpoint de sous-arbre** (`/codes/{LEGISCTA}` renvoie juste `{title, doc_id_stable}`, `/generate-toc/{LEGISCTA}` renvoie `root: []`). On fait donc le drill-down **côté serveur MCP** : un appel, cache mémoire/disque par code, sortie élaguée au nœud demandé (`plan_code`). La levée de l'ambiguïté « Livre III » vient des deux racines (législatif/réglementaire) + plages d'articles.
* **Textes non codifiés** : `generate-toc` renvoie `root: []`. Le document complet (93 ko pour 57 articles, 281 ko pour Sapin II, 175 articles ; ord. 2016-131 : 148 ko, 10 articles) contient des ancres `<a name="article_17">` et des titres `<div class="bold textAlignCenter">…<a id="etl_title_N">` : on extrait articles et plan côté client (`split_text_html_simple`, `outline_text_html`). Un appel par texte.

### 1.8 Décisions et doctrine liées
* **Décisions** : `search` + `legiFiltre` (§1.2) — fiable, paginé, filtrable par juridiction (label), date, tri ; remplace « Visé par la décision » de `/links` (600+ liens tronqués, instable). `critSelection`, `codePublicationJp` (publié au Bulletin…) sont des facettes supplémentaires (non testées comme filtres).
* **Doctrine / JurisClasseur** : `legiFiltre` ne marche pas. Marche : `search q='"L. 442-1" "code de commerce"'` + `typeDoc=DOCTRINE`, puis vérification sur `source.taxo.leg_refcited_article` (contient `L. 442-1`) ; 713 résultats, les fascicules pertinents en tête (Fasc. 270 « Article L. 442-1, I, 1° »), collection dans `source.encyclo.codePublicationLabel`. `/links?jp=true` « Cité par » (397 liens pour L. 442-1, 362 pour L. 212-1, 222 ko) donne le recensement exhaustif mais est le point le plus lent et le plus sujet au timeout ; il reste en fallback.
* Autres : `GET /api/navigation/links/{docFulltnc}?jp=false` pour Sapin II donne « Cité par » (71 contenus de doctrine) en 1 appel.

### 1.9 Ce qui a un comportement d'erreur trompeur
* Un id mal formé sur `/links` → `200 []` (pas 404). Un nom de filtre inconnu → ignoré. Une valeur d'enum inconnue → 500 `DocumentType`/`FilterType`. 500 `Gateway Timeout api-graph` → temporaire/déterministe selon l'article.
* Un `records` peut dépasser 60 s dans de rares cas (une fois observé : 15 ko reçus puis timeout, sur une ancienne version de l'art. 1240 ; OK au second essai) → mettre un timeout court (25 s) et 1 retry.

---------------------------------------------------------------------------------------------------

## 2. Benchmark (prototype `bench.py`, appels = appels HTTP logiques, sans compter le cache)

| # | Tâche | Appels | Résultat | Sortie |
|---|---|---|---|---|
| 1 | C. civ. 1240 courant + annotations | 4 (search, metadata, links, records) ; 3 si on prend les dates dans le hit | texte exact (« version en vigueur depuis 2016-10-01, modifié par Ord. 2016-131 »), plan des annotations (243 car., un NB), versions 1804→2016→en vigueur | 0,65 ko |
| 2a | C. trav. L. 1234-9, historique + texte au 2015-06-01 | 4 | 3 versions (2008-05-01, 2008-06-27, 2017-09-24), version lue = LEGIARTI000019071120 (« du 27 juin 2008 au 24 septembre 2017 », texte 2008 sans le renvoi aux décrets de 2017) | 0,9 ko |
| 2b | CPC 700 au 2019-01-01 | 5 (dont 2 retries /links) | **ÉCHEC partiel** : /links 500 (graphe) ; texte courant (2022) + message « historique indisponible » + 48 titres d'annotations | 2,6 ko |
| 3 | C. conso. Livre II législatif → article | 5 (search code, arbre 430 ko en 1 appel, search L. 212-1, records, …) | plan racine (2 parties, 8 livres avec plages `[L. 211-1 → L. 253-2]`), Livre II sur 2 niveaux (Titres/Chapitres + nb de sous-éléments), L. 212-1 (clauses abusives) lu | 10 ko (réductible : plan racine 3 k + Livre II 3 k + article) |
| 4 | Sapin II, art. 17 | 2 (search NOR/numéro, records 281 ko) | art. 17 intégral (version « modifié par LOI 2025-532 »), 175 articles indexés | 6,3 ko |
| 5 | Ord. 2016-131, art. 9 | 2 | art. 9 intégral (dispositions transitoires, contrats avant le 1er octobre 2016) ; le re-ranking écarte la loi de ratification classée n°1 | 1 ko |
| 6 | Décret 2019-1333, dispositions principales | 2 | plan à 8 sections avec plages d'articles (art. 1–57) | 0,9 ko |
| 7 | Arrêté/décret récent du JORF 2026 | 2 (search tri date + records) | Décret n° 2026-1111 du 1er déc. 2026 (NOR TECL2630910D, JORFTEXT000055175160, en vigueur 2026-12-03) lu | 1,1 ko |
| 8 | Cass. citant 1240, 2 ans | 2 (résolution + search legiFiltre) | **554** décisions, 10 par page, tri date, juridiction filtrée sur le label | 1,2 ko / page |
| 9 | Fascicules JurisClasseur sur L. 442-1 | 1 | 713 hits doctrine, fascicules JCl. Concurrence-Consommation/Commercial/Contrats-Distribution en tête, `cite=True` vérifié | 1,4 ko |

Résolution (hors benchmark) : 24 formes de citation testées sur le parseur, toutes correctes (cf. §4) ; 7 résolues en live.

---------------------------------------------------------------------------------------------------

## 3. Jeu d'outils proposé (5 outils « législation » + conservation des outils JP/doctrine)

Principe : l'agent manipule des **références** et des **ids stables** (`LG_SLD-…`, `LG_FULLTNC-…`) ; un seul outil sait lire (tout type de texte) ; les listes (JP, doctrine) sont paginées et filtrées côté serveur Lexis ; aucune réponse > ~8 000 car. par défaut.

### 3.1 `trouver_texte(reference, limite=5)`
Docstring (vue par le LLM) :
> Résout une référence juridique française en identifiant Lexis exploitable. Accepte : « art. 1240 C. civ. », « L. 1234-9 C. trav. », « article 700 CPC », « loi n° 2016-1691 art. 17 », « ordonnance 2016-131 », « décret n° 2019-1333 », « arrêté du 8 octobre 2020 relatif à… », un NOR (« ECFM1605542L »), un id Légifrance (LEGIARTI…, JORFTEXT…) ou le nom d'un code seul (« code de la consommation »). Retourne l'id Lexis, l'id Légifrance, le type, les dates de validité, et des candidats si ambigu. À utiliser avant `lire_texte_legal`, `jurisprudence_citant` ou `plan_texte`. Ne lit pas le contenu.

Sortie (markdown compact) :
```
Résolu (confiance haute) : Code civil – art. 1240 — id `LG_SLD-LEGIARTI000032041571_0WJN` (Légifrance LEGIARTI000032041571) — en vigueur depuis 2016-10-01
Candidats voisins : - Code civil – art. 1241 `…`
Via : recherche CODES vérifiée sur nomCode+numeroArticle (1 appel)
```
Algorithme : `parse_ref` → (a) id Légifrance : mapping calculé (+ 1 `metadata` pour vérifier) ; (b) code+article : `search(q="<libellé> <article>", typeDoc=CODES)`, vérification `nomCode`+`numeroArticle`, sinon top-5 `type=ARTICLE` en candidats ; (c) texte : `search(q="<nature> n° <num> [date]", typeDoc=LEGISLATION_FRANCAISE, size=10)` + re-ranking titre (commence par la nature, `n°\s*<num>\b`, date) ; (d) NOR : `search(q=<NOR>)` ; (e) échec → fallback §6. Retourne toujours `kind` = code_article | texte | texte_article | code (+id de l'arbre `SLD-LEGITEXT…`) | convention | inconnu.
Plafond : 5 candidats, ≤ 1 500 car.

### 3.2 `lire_texte_legal(reference_ou_id, article=None, date=None, annotations="plan", max_car=8000)`
Fusionne `lire_article_code` + `lire_texte` pour le droit positif.
> Lit un article de code ou un article d'un texte (loi, ordonnance, décret, arrêté…) tel qu'en vigueur, ou à une date donnée pour les articles de codes. `reference_ou_id` : référence libre (« art. 1240 C. civ. ») ou id de `trouver_texte`. Pour un texte non codifié, passer `article="17"` (sans `article`, renvoie le plan avec les plages d'articles). `date="2015-06-01"` (articles de codes uniquement) lit la version en vigueur à cette date. `annotations` : « plan » (titres des annotations LexisNexis, défaut), « tout », « non », ou un mot-clé (« référé ») pour ne lire que les sections correspondantes. Exemples : `lire_texte_legal("L. 1234-9 C. trav.", date="2015-06-01")` ; `lire_texte_legal("loi 2016-1691", article="17")`.

Sortie :
```
## Code du travail – art. L. 1234-9 — `LG_SLD-LEGIARTI000019071120_0WJN` (Légifrance LEGIARTI000019071120)
_Version en vigueur du 27 juin 2008 au 24 septembre 2017 — modifié par LOI n°2008-596 art. 4_
<texte>
### Annotations LexisNexis (mise à jour 5 mai 2026) — 28 187 car.  [plan: titres]
### Versions (3)  — ids réutilisables avec `date` ou `lire_texte_legal(id)`
- 2008-05-01 → 2008-06-27 `…`
- 2008-06-27 → 2017-09-24 `…` (lue)
- 2017-09-24 → en vigueur `…`
### Contexte
Cité par 713 contenus de doctrine ; 554 arrêts Cass. depuis 2024 → `jurisprudence_citant`, `doctrine_liee`
```
Détails : versions incluses par défaut (coût : 1 appel `links?jp=false`, ~0,7 s) ; si `/links` échoue → ligne « Historique indisponible (erreur serveur Lexis sur les articles très cités) ; version courante affichée ; si une date est demandée, l'indiquer clairement et consulter Légifrance », jamais un faux texte. Compteurs « citant » = 1 appel `search` de taille 0 chacun (optionnel, `contexte=True`). Texte non codifié : télécharge le document complet, découpe par `article_N`, **renvoie un seul article** (+ « Modifié par … » si présent) ; `max_car` pour tronquer (avec `…[suite: article X alinéa …]`). Retire le JSON de queue. Si l'id est un `JP_/EN_/PS_`, renvoyer vers `lire_decision` / `lire_doctrine`.

### 3.3 `plan_texte(id, noeud=None, profondeur=1)`
> Table des matières paresseuse d'un code ou d'un texte. Sans `noeud` : parties et livres (2 niveaux max). Avec `noeud` (id `LG_SLD-LEGISCTA…` donné par un appel précédent) : sous-niveaux de ce nœud, avec la plage d'articles `[L. 211-1 → L. 253-2]` et l'id de chaque article. `id` : nom de code (« code de la consommation »), `SLD-LEGITEXT…` ou id `LG_FULLTNC-…` d'un texte. Ne renvoie jamais l'arbre entier ; max 120 lignes.

Codes : 1 appel `GET /api/navigation/codes/SLD-LEGITEXT…` (430 ko pour un grand code, caché sur disque/processus 24 h ; le 138 k car. du plan à 6 niveaux n'arrive jamais au LLM). Textes : plan extrait des titres du document (cache). Les deux racines (législative / réglementaire) sont toujours nommées : plus d'ambiguïté « Livre III ».

### 3.4 `jurisprudence_citant(id, juridiction=None, depuis=None, jusqua=None, publiees_seulement=False, page=1, taille=10)`
> Décisions qui citent un article de code (ou un texte). `id` : id de l'article (version courante) donné par `trouver_texte`. `juridiction` : « Cour de cassation », « Cour d'appel », « Conseil d'État »… ; `depuis`/`jusqua` : dates ISO (« 2024-12-06 ») ; résultats triés du plus récent au plus ancien ; indique le total exact. Exemple : `jurisprudence_citant("LG_SLD-LEGIARTI000032041571_0WJN", juridiction="Cour de cassation", depuis="2024-12-06")`. Lire une décision : `lire_decision(id)`.

Implémentation : `search("", typeDoc=JURISPRUDENCE, legiFiltre=[id], classeJuridiction=[label], sort=DOCUMENT_DATE, from/to, offset=(page-1)*taille)`. Dédoublonnage des paires « texte intégral / analyse JurisData » (`_1_0KRH`) par titre ; marquer « [analyse JurisData disponible] ». Attention : `legiFiltre` est lié à **la version** de l'article ; pour l'historique prévenir que les décisions anciennes visent les versions antérieures (option `toutes_versions=True` = 1 appel par version, cap 5).

### 3.5 `doctrine_liee(id_ou_reference, type="fascicules", page=1)`
> Doctrine commentant un article ou un texte : fascicules JurisClasseur (collection, n° de fascicule), puis revues. Exemple : `doctrine_liee("C. com. L. 442-1")` → Fasc. 270 « Article L. 442-1, I, 1° ». Ids réutilisables avec `lire_doctrine(id)` (lecture ToC-first).

Implémentation : `search('"<art>" "<libellé code>"', typeDoc=DOCTRINE)` ; garder `DOCTRINE_FASCICULE` (ou revues), valider sur `taxo.leg_refcited_article`, bonus de rang si le titre contient l'article ; groupage par collection ; fallback : `links jp=true` section « Cité par » (peut échouer, plus lourd). Pour un texte non codifié : `links` (fiable, 71 liens pour Sapin II).

### 3.6 `versions` : pas un outil séparé
La liste des versions est incluse dans `lire_texte_legal` (et via `date=`). Un outil distinct n'apporte rien de plus que l'appel dédié (même coût). Option : paramètre `versions_seulement=True`.

### 3.7 Conventions collectives / JORF brut
`rechercher(…, source="convention_collective"|"jorf"|"legislation"|"codes")` (extension de l'outil existant : ajouter les alias de `typeDoc` `CODES`, `LEGISLATION_FRANCAISE`, `CONVENTION_COLLECTIVE`, `JORF`, au lieu du mapping erroné `SOURCES_CODE→REVUES` de `search.py`). Les conventions collectives se lisent avec `lire_texte` / `lire_doctrine`-like (fiche synthétique `CC_SCC-…`) — non prototypé en lecture.

---------------------------------------------------------------------------------------------------

## 4. Parseur de références (`parse_ref` dans `legis.py`)

Ordre d'évaluation (le premier qui gagne) :
1. **Id Lexis** : `^(LG_|JP_|JU_|JK_|EN_|PS_|FP_|JF_|CC_)…` → `docid`.
2. **Id Légifrance** : `\b(LEGIARTI|LEGITEXT|LEGISCTA|JORFTEXT|JORFARTI|JORFSCTA)\d{12}\b`.
3. **NOR** : `\b[A-Z]{3,4}[A-Z]?\d{7}[A-Z]\b` (+ `art. N` optionnel).
4. **Texte + numéro** : `(?<![\w-])(?:loi organique|l\.\s*org|lo|ordonnance|ord\.|décret-loi|décret|décr\.|d\.|arrêté|arr\.|loi|l\.|circulaire|circ\.|instruction|directive|règlement)\s*(?:n°|no|nº|num\.?)?\s*(\d{2,4}-\d{1,5})\b` ; si un alias de code est présent (« D. 441-1 C. trav. ») on **abandonne** cette branche (collision `D.`/`L.` = décret/loi vs. partie D/L d'un code). Date optionnelle `(\d{1,2}|1er) (mois) (\d{4})`, article optionnel `art(icle)?\.? ([LRDA]\. ?)?\d+(-\d+)*`.
5. **Texte sans numéro** (arrêtés, circulaires) : `(arrêté|circulaire|instruction)\s+du\s+<date>` + mots du titre → recherche sur `LEGISLATION_FRANCAISE`.
6. **Code + article** : alias de code (le plus long d'abord, ex. « code de la consommation » avant « code ») ; l'article est cherché sur le reste : `(?:art(?:icle|\.)? )?([LRDA]\.? ?)?\d+(?:-\d+)*(?: bis|ter|quater|…)?`, normalisé en « L. 1234-9 » / « 700 ». Gère les deux ordres (« art. 1240 C. civ. » / « C. trav., art. L. 1234-9 » / « l'article 700 du CPC »).
7. Sinon `free` → recherche libre.

Testé (24 cas, tous OK ; cf. `t1.py`) : `art. 1240 C. civ.`, `C. trav., art. L. 1234-9`, `article L1234-9 du code du travail`, `CPC 700`, `l'article 700 du CPC`, `C. com. L. 442-1`, `R. 1454-14 C. trav.`, `D. 441-1 C. trav.` (code, pas décret), `loi n° 2016-1691 art. 17`, `loi 2016-1691 du 9 décembre 2016, art. 17`, `Ordonnance n° 2016-131 du 10 février 2016`, `ord. 2016-131 art. 9`, `décr. 2019-1333`, `LO n° 2022-400`, `arrêté du 8 octobre 2020 …`, `circulaire du 3 mars 2020`, NOR, LEGIARTI, JORFTEXT, `Code de la consommation`.
Limites : « 1240 » seul = `free` (code non déduit) ; les abréviations rares (« C. rur. », « C. mon. fin. ») dépendent de `ABBR` ; ambiguïtés « CC » (code civil / Conseil constitutionnel) → retirée de l'alias par défaut ; `L.` isolé (« L. 111-1 ») sans code → demander le code (candidats multi-codes via `search` sans libellé).

**Table des codes** : `NC_`→libellé : 78 entrées lues dans l'agrégat Lexis (`load_code_labels`) ; alias = libellé normalisé (casse/accents/apostrophes) + `ABBR` (50 abréviations manuscrites). `tocId` récupéré à la résolution. Rafraîchir par job (1 appel) ou au démarrage, cache 7 j.

---------------------------------------------------------------------------------------------------

## 5. Dégradation gracieuse

| Défaillance | Détection | Comportement |
|---|---|---|
| `/links` 500 (timeout graphe) | HTTP 500 + `Gateway Timeout` | 1 retry (2 s), puis : texte courant + « Historique des versions indisponible côté Lexis pour cet article très cité (erreur serveur) » ; si `date` demandée : **ne pas** renvoyer la version courante comme si elle convenait ; dire « version à la date non récupérable », et pointer vers Légifrance (cf. §8). `doctrine_liee` et `jurisprudence_citant` n'utilisent pas /links, donc non affectés |
| `records` vide / timeout | statut ≠ 200 ou corps sans `data:` | 1 retry, timeout 25 s |
| Résolution ambiguë | plusieurs candidats avec score égal | renvoyer le tableau de candidats (nature, n°, date, id) |
| Résolution impossible | 0 hit | fallback : `search(q=reference, typeDoc=LEGISLATION_FRANCAISE|CODES)` top 5 + suggestion de reformuler |
| Texte hors abonnement | HTTP 403 | message FR existant (TokenRejectedError) |
| Taille | > `max_car` | tronquer avec marqueur et indiquer comment continuer (article suivant, `annotations="<mot-clé>"`) |
| Version à date > début de la tête | `date` ≥ début de la version courante | simple, version courante |

---------------------------------------------------------------------------------------------------

## 6. Que faire des 12 outils actuels

| Outil actuel | Décision |
|---|---|
| `guide` | **Garder**, réécrire (5 nouveaux outils + arbre de décision « droit positif → trouver_texte ; jurisprudence → …») |
| `rechercher` | **Garder** (sert la doctrine, la JP, les JO, les CC) ; ajouter `source=` (codes, législation, convention, jorf) en corrigeant les alias `typeDoc` ; docstring : « pour un article de code ou un texte, préférer `trouver_texte` » |
| `rechercher_decision` | Garder (JP) |
| `lire_decision`, `lire_doctrine`, `metadata_document`, `frise_chronologique` | Garder (JP/doctrine) |
| `lire_article_code` | **Remplacer** par `lire_texte_legal` (alias déprécié 1 version) |
| `lire_texte` | Garder pour `EN_/PS_/FP_/CC_` ; pour `LG_` rediriger vers `lire_texte_legal` |
| `arborescence_code` | **Supprimer** → `plan_texte` (la table de 15 codes disparaît, id mal formés corrigés) |
| `table_des_matieres` | Garder pour doctrine (`/generate-toc` est vide pour la législation) |
| `liens_document` | Garder pour JP/doctrine ; pour `LG_` il est remplacé par `jurisprudence_citant`/`doctrine_liee` (il reste utilisable avec `jurisprudence=false`) ; ajouter retry et message d'erreur FR « timeout du graphe Lexis » |

Total : 12 − 2 (`lire_article_code`, `arborescence_code`) + 5 = 15 outils ; ou 13 si `doctrine_liee` est replié dans `jurisprudence_citant(type=…)` (je recommande de les séparer : usages et sorties différents).

---------------------------------------------------------------------------------------------------

## 7. Ce qui est impossible / non obtenu (honnêteté)

1. **Version à une date pour les articles très cités** (CPC 700 au 2019-01-01 testé : impossible) : `/links` en timeout déterministe ; anciennes versions non indexées ; ids des versions non calculables. Fonctionne pour les articles peu liés (1240, L. 1234-9, L. 442-1 testés).
2. **Historique des textes non codifiés** (loi, décret, ordonnance) : seulement la consolidation courante (date d'entrée en vigueur), pas de version à date ni versions article par article.
3. **Textes UE / internationaux** : l'agrégat `SOURCES_LEGISLATIONEUROINTER` existe mais **aucune valeur de filtre trouvée** (11 variantes 500) ; une recherche libre RGPD ne renvoie que de la doctrine. Ne pas promettre le droit européen ; renvoyer vers EUR-Lex / Légifrance.
4. **Filtre par nature/numéro/NOR** natif : inexistant (pas de facette de nature) ; tout passe par la requête texte + re-ranking (le NOR est précis, le numéro est fiable avec filtre).
5. **Annotations structurées** : pas d'endpoint, uniquement HTML embarqué ; les décisions citées dans les annotations sont du texte (pas d'ids) ; certaines versions ne sont pas annotées (L. 442-1 version 2026-08 sans annotation ; 1240 = un NB). Il faut donc compléter par `jurisprudence_citant` + `doctrine_liee`.
6. **Dédoublonnage JP** : les entrées `_1_` (analyse JurisData) coexistent avec le texte intégral ; le comptage de `total` peut les doubler.
7. Conventions collectives : repérées (filtre `CONVENTION_COLLECTIVE`), lecture non prototypée.
8. `total` plafonné à 10 000 (« +500 ») au-delà ; pas de pagination au-delà.
9. Étendue du test : ~115 requêtes ; pas de test de charge ; comportement des 500 mesuré sur 4 articles seulement.

---------------------------------------------------------------------------------------------------

## 8. Où renvoyer vers les MCP Légifrance (OpenLégi / Légifrance)

* Texte officiel **à une date** quand `/links` échoue (articles très cités : CPC 700…) ou pour un texte non codifié (version antérieure) : « consulter Légifrance (LEGIARTI… fourni dans la sortie) ».
* Droit UE/international, textes avant 1800/abrogés très anciens, JORF brut non consolidé de grande taille, travaux préparatoires, décisions du Conseil constitutionnel/CE (si Lexis moins bien couvert), JORF « dernier numéro », « liens de concordance ».
* Dans les docstrings : « Pour une version à une date non récupérable, utiliser le MCP Légifrance avec l'id Légifrance (`LEGIARTI…`) renvoyé ici. » La valeur de Lex360 : **annotations, JP citant, doctrine/JurisClasseur** ; celle de Légifrance : texte brut officiel et sélection par date (à vérifier côté outils OpenLégi).

---------------------------------------------------------------------------------------------------

## 9. Plan de migration

1. **Transport** (déjà en cours par un autre agent) : exposer un timeout GET court + retry sur 500 `Gateway Timeout` ; classer `ServerError(graph timeout)` pour `/links`.
2. **`lex360/legislation/`** (nouveau paquet, ne touche pas `client.py` existant) : `refs.py` (parseur + `code_aliases`), `resolve.py`, `content.py` (nettoyage SSE, extraction article/annotations, découpe FULLTNC), `versions.py`, `tree.py` (cache + élagage), `cites.py` (JP + doctrine). Reprise de `legis.py` (prototype) + modèles pydantic.
3. **`search.py`** : corriger `TYPEDOC_ALIASES` (`SOURCES_CODE→CODES`, `SOURCES_LEGISLATION→LEGISLATION_FRANCAISE`, ajouter `CONVENTION_COLLECTIVE`, `JORF`) ; ajouter `date_from/date_to` en ISO ; filtres `legiFiltre`, `classeJuridiction` (label).
4. **mcp_server.py** : ajouter les 5 outils ; `lire_article_code` en alias déprécié (redirige) ; retirer `arborescence_code` et `_CODES_CONNUS` ; mettre à jour `_TOOL_CATALOG`/`guide`.
5. **Docs** : `docs/api-lexis360.md` (sections « typeDoc CODES / LEGISLATION_FRANCAISE », « identifiants », « versions COMBINING », « timeout graphe »), README (liste d'outils, exemples).
6. **Bascule** : release 0.4.0 avec alias ; 0.5.0 suppression des anciens outils.

## 10. Plan de test

* **Unitaires (hors réseau)** : `parse_ref` (table de 40 citations, dont les collisions D./L., ordres inversés, bis/ter), `norm_article`, mapping LEGI→Lexis, découpe FULLTNC sur `sapin2.html` / `art1240.html` / `com442.html` gelés (fixtures anonymes), `outline`, élagage d'arbre sur `conso_tree.json` (réduit), calcul des intervalles de versions et `version_at` (bornes : veille/jour d'entrée en vigueur), formatage de sortie ≤ plafonds.
* **Contrat (marqué `live`, opt-in, jeton requis)** : un test par tâche du benchmark ; vérifie l'invariant (article résolu = `nomCode`+`numeroArticle`, version à date a une bannière contenant la date, `total` JP > 0) ; tolérant au timeout de graphe (skip sur 500 `api-graph`).
* **Régression d'erreurs** : simulation HTTP 500 `Gateway Timeout` → message de dégradation (aucun faux texte), `records` vide → retry.
* **Sécurité** : le jeton n'apparaît dans aucun log/sortie (test de grep sur les logs).
* **Alias de codes** : chaque `NC_` de `ABBR` présent dans l'agrégat live (test live) ; couverture des 78 libellés.

## 11. Estimation d'effort

| Lot | Jours |
|---|---|
| Paquet `legislation` (parseur, résolution, contenu, versions, plan, JP/doctrine) à partir du prototype | 3 |
| Outils MCP + docstrings FR + `guide` + alias de compatibilité | 1,5 |
| Corrections `search.py` / transport (retry, timeout) | 0,5 |
| Tests unitaires + fixtures + tests live | 2 |
| Docs (api-lexis360.md, README) | 0,5 |
| Recette sur 40 références réelles + ajustement du re-ranking (arrêtés, circulaires, conventions) | 1 |
| **Total** | **≈ 8,5 jours** (≈ 5 j pour un MVP : trouver_texte + lire_texte_legal + jurisprudence_citant) |
Hors périmètre / suite : lecture des conventions collectives, droit UE (filtre à découvrir via l'UI), versions à date des articles très cités (nécessite une autre piste, p. ex. capturer le trafic du sélecteur de version de l'UI).
