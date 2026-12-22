# Guide d’installation détaillé de l’extension Lex360 pour Claude Desktop

Ce guide complète le [README](README.md). Il détaille chaque étape. En cas de problème, voir la section [Dépannage](#dépannage) en bas de cette page.

> Vous utilisez un agent en ligne de commande (Claude Code, Mistral Vibe…) ou un autre client MCP plutôt que Claude Desktop&nbsp;? Suivez [docs/agents-cli.md](docs/agents-cli.md). Seule l’[étape 4](#étape-4-récupérer-le-jeton-lexis-360) (récupérer le jeton) vous concerne ici.

Quelques mots employés dans ce guide&nbsp;:

- **Extension**&nbsp;: une extension Claude Desktop, à ne pas confondre avec les «&nbsp;plug-ins&nbsp;», un autre système. Lex360 est fourni sous la forme d’un fichier `.mcpb`, le paquet d’installation d’une extension.
- **Jeton**&nbsp;: une longue suite de caractères qui prouve à Lexis&nbsp;360 que vous êtes connecté. Il expire environ 24&nbsp;h après sa création.
- **Favori («&nbsp;bookmarklet&nbsp;»)**&nbsp;: un favori de navigateur qui exécute un petit programme au lieu d’ouvrir une page. Ici, il copie votre jeton en un clic.

## Prérequis

- [Claude Desktop](https://claude.ai/download) installé
- Un abonnement [Lexis 360 Intelligence](https://www.lexis360intelligence.fr/) actif

Rien d’autre à installer&nbsp;: ni Python, ni `uv`. Claude Desktop embarque son propre environnement d’exécution pour les extensions. À l’installation, il télécharge les bibliothèques dont Lex360 a besoin, aux versions exactes fixées par cette version de l’extension (une connexion à Internet est nécessaire)&#8239;; voir [Versions des dépendances](README.md#versions-des-dépendances).

## Étape 1. Télécharger le fichier `.mcpb`

1. Ouvrez la page de la [dernière version publiée](https://github.com/pgchenu/Lex360/releases/latest).
2. Descendez tout en bas de la page, jusqu’à la liste «&nbsp;Assets&nbsp;».
3. Cliquez sur `lex360-<version>.mcpb` (`<version>` est le numéro de la version).

Le fichier arrive dans le dossier **Téléchargements** de votre ordinateur.

## Étape 2. Ouvrir la page Extensions de Claude Desktop

1. Ouvrez les **Paramètres** de Claude Desktop.
2. Dans la rubrique **Application de bureau** du menu de gauche, choisissez **Extensions**.
3. Cliquez sur **«&nbsp;Gérer&nbsp;»**.

Si «&nbsp;Application de bureau&nbsp;», «&nbsp;Extensions&nbsp;» ou «&nbsp;Gérer&nbsp;» n’apparaît pas, quittez complètement Claude Desktop (menu «&nbsp;Quitter&nbsp;» ou barre des tâches, pas seulement la fenêtre) et relancez-le. L’ancienne entrée «&nbsp;Paramètres → Extensions&nbsp;» n’existe plus&nbsp;: passez bien par «&nbsp;Application de bureau&nbsp;».

## Étape 3. Installer l’extension

1. Ouvrez l’**Explorateur de fichiers** de Windows (ou le Finder sur Mac), allez dans Téléchargements et **faites glisser le fichier `.mcpb` à la souris sur la page Extensions** de Claude Desktop, ouverte à l’étape précédente.
   - Variante&nbsp;: sur cette même page, «&nbsp;Paramètres avancés&nbsp;» → «&nbsp;Install Extension…&nbsp;» ouvre un sélecteur de fichier&#8239;; choisissez le fichier `.mcpb`.
2. Claude Desktop affiche un aperçu de l’extension et de ses outils, avec un avertissement (voir ci-dessous). Cliquez sur **Installer**.

> Cet avertissement est standard pour toutes les extensions locales («&nbsp;L’installation donnera accès à tout ce qui se trouve sur votre ordinateur&nbsp;»). Il ne vise pas Lex360 en particulier. N’installez que des extensions dont la source est de confiance&#8239;; le code de celle-ci est public dans ce dépôt.

**Ce qui ne marche pas&nbsp;:**

- **Plug-ins → Ajouter → «&nbsp;Importer un plug-in&nbsp;»** refuse le fichier («&nbsp;Seuls les fichiers .zip, .plugin, .skill et .md sont acceptés&nbsp;»)&nbsp;: les plug-ins sont un autre système.
- **Glisser le fichier dans la fenêtre de conversation** ne fait que le joindre au message.
- **Double-cliquer sur le fichier dans l’Explorateur Windows** ne fonctionne plus&nbsp;: Claude n’est pas associé à ce type de fichier et Windows demande avec quelle application l’ouvrir.

## Étape 4. Récupérer le jeton Lexis 360

Le jeton est une longue suite de caractères qui prouve à Lexis&nbsp;360 que vous êtes connecté. Il est valable environ 24&nbsp;h&#8239;; l’extension vous dit quand il est expiré.

**Ne collez jamais le jeton dans une conversation, un e-mail ou un fichier&nbsp;: il se colle uniquement dans le réglage de l’extension.**

### Méthode recommandée&nbsp;: le favori «&nbsp;Lex360 token&nbsp;»

Un favori spécial (un «&nbsp;bookmarklet&nbsp;») copie votre jeton dans le presse-papiers en un clic. Attention au piège&nbsp;: **ne collez pas le code dans la barre d’adresse du navigateur**. Chrome et Edge en retirent alors le début (`javascript:`) et le code ne fonctionne plus. Il faut le coller dans le champ d’adresse du **favori**.

1. Affichez la barre des favoris&nbsp;: Ctrl+Maj+B dans Chrome et Edge&#8239;; dans Firefox, clic droit sur la barre d’outils → «&nbsp;Barre personnelle&nbsp;».
2. Ajoutez un favori nommé «&nbsp;Lex360 token&nbsp;» (par exemple clic droit sur la barre des favoris → «&nbsp;Ajouter une page…&nbsp;» ou «&nbsp;Ajouter un favori…&nbsp;»).
3. Collez le code ci-dessous (également disponible dans [`bookmarklet.txt`](bookmarklet.txt)) dans le champ **URL / Adresse** du favori, et vérifiez qu’il commence bien par `javascript:`&nbsp;:
   ```js
   javascript:(()=>{const H='lexis360intelligence.fr';if(!location.hostname.endsWith(H)){if(confirm('Ouvrir Lexis 360 ? (connectez-vous via votre portail puis recliquez sur ce favori)'))location.href='https://www.'+H+'/';return;}const t=localStorage.getItem('access_token');if(!t){alert('Aucun token. Connectez-vous d\'abord (portail universitaire le cas échéant), puis recliquez sur ce favori.');location.href='https://www.'+H+'/';return;}const c=t.replace(/^"|"$/g,'');navigator.clipboard.writeText(c).then(()=>alert('Token copié ('+c.length+' chars, finit par …'+c.slice(-12)+')'),()=>prompt('Copiez le token :',c));})();
   ```
4. Connectez-vous à [lexis360intelligence.fr](https://www.lexis360intelligence.fr/), directement ou via votre université ou votre cabinet (connexion SSO ou ENT).
5. Une fois la page Lexis&nbsp;360 chargée, cliquez sur le favori «&nbsp;Lex360 token&nbsp;»&nbsp;: le jeton est copié dans le presse-papiers (une fenêtre le confirme).

Si vous cliquez sur le favori hors d’une session connectée, il vous redirige vers Lexis&nbsp;360 pour vous reconnecter. Si la copie automatique est refusée par le navigateur, le jeton s’affiche dans une fenêtre pour que vous le copiiez à la main.

### Méthode alternative&nbsp;: la console du navigateur

1. Connectez-vous sur lexis360intelligence.fr.
2. Ouvrez la console (`F12` puis onglet **Console**). Chrome peut vous demander de taper d’abord `allow pasting` dans la console, puis Entrée, avant d’accepter un texte collé.
3. Tapez `localStorage.getItem('access_token')` puis Entrée.
4. Copiez la valeur retournée (les guillemets éventuels sont retirés automatiquement).

## Étape 5. Coller le jeton dans l’extension

Après l’installation, Claude Desktop vous demande le jeton. Si la demande n’est pas apparue, ouvrez les réglages de Lex360 sur la page Extensions (**Paramètres → Application de bureau → Extensions**, puis le bouton **«&nbsp;Configurer&nbsp;»** de Lex360). Collez le jeton (`Ctrl+V` ou `Cmd+V`) dans le champ «&nbsp;Jeton Lexis 360&nbsp;» et cliquez sur **Enregistrer**. Le champ est masqué&nbsp;: c’est normal.

## Étape 6. Vérifier l’activation

Une fois installée, l’extension apparaît dans la page **Plug-ins** de Claude Desktop (c’est aussi là qu’on la désinstalle). Vérifiez qu’elle est activée.

Dans une conversation, vérifiez que l’extension Lex360 est bien cochée parmi les outils disponibles, puis posez une question.

![Claude consulte le JurisClasseur Administratif via Lexis 360, avec les références des documents lus](screenshots/screenshot9.png)

---

## Renouveler le jeton

Le jeton expire environ 24&nbsp;h après sa création. Quand il est absent, mal formé, expiré ou refusé, l’extension l’indique dans sa réponse&nbsp;: il faut alors le renouveler.

1. Connectez-vous à Lexis&nbsp;360 et cliquez sur le favori «&nbsp;Lex360 token&nbsp;» (étape 4) pour copier un nouveau jeton.
2. Dans **Paramètres → Application de bureau → Extensions**, ouvrez les réglages de Lex360 (bouton **«&nbsp;Configurer&nbsp;»**).
3. Collez le nouveau jeton dans le champ «&nbsp;Jeton Lexis 360&nbsp;» et cliquez sur **Enregistrer**. L’extension prend le nouveau jeton en compte&#8239;; si une conversation en cours ne le voit pas, ouvrez une nouvelle conversation ou relancez Claude Desktop.

Ne collez jamais le jeton ailleurs que dans ce réglage.

## Mettre à jour l’extension

Quand une nouvelle version est publiée, Lex360 l’annonce une fois par session, à la fin d’une réponse («&nbsp;Une nouvelle version de Lex360 est disponible…&nbsp;»), ainsi que dans chaque réponse de l’outil `guide`. Pour l’installer, refaites les [étapes 1 à 3](#étape-1-télécharger-le-fichier-mcpb) avec le nouveau fichier `.mcpb`&nbsp;; si le jeton est redemandé, collez-le à nouveau (étape 5). Pour ne plus recevoir cet avis, cochez «&nbsp;Désactiver la vérification des mises à jour&nbsp;» dans les réglages de Lex360 (bouton **«&nbsp;Configurer&nbsp;»**) : Lex360 ne contactera plus GitHub (voir le [guide technique](docs/technique.md#avis-de-mise-à-jour)).

## Dépannage

**Premier réflexe quand Lex360 échoue**&nbsp;: demandez à Claude «&nbsp;lance le diagnostic Lex360&nbsp;». Il vérifie le jeton (présent, expiré, refusé), la connexion à Lexis&nbsp;360, les certificats de sécurité, la version installée et la lenteur des dernières requêtes, et indique quoi faire. Si le problème persiste, demandez-lui de «&nbsp;signaler le problème&nbsp;»&nbsp;: il prépare un lien vers une [issue](https://github.com/pgchenu/Lex360/issues) GitHub déjà remplie avec ce diagnostic. Rien n’est envoyé sans vous&nbsp;: ouvrez le lien, relisez le texte, complétez-le (sans nom de client ni détail d’un dossier), puis cliquez sur «&nbsp;Submit new issue&nbsp;» (un compte GitHub gratuit est nécessaire&#8239;; sans compte, copiez le texte proposé par Claude et transmettez-le au développeur). Le diagnostic ne contient ni votre jeton, ni les documents consultés, ni vos recherches.

- **«&nbsp;Extensions&nbsp;» n’apparaît pas dans les paramètres**&nbsp;: il faut Claude Desktop (Windows ou macOS), pas la version web. Redémarrez Claude Desktop (menu «&nbsp;Quitter&nbsp;»). Dans une organisation Team ou Enterprise, les administrateurs peuvent désactiver les extensions&#8239;; contactez-les.
- **Le fichier est refusé, simplement joint à la conversation, ou Windows demande avec quelle application l’ouvrir**&nbsp;: voir «&nbsp;Ce qui ne marche pas&nbsp;» à l’étape 3.
- **L’extension ne démarre pas**&nbsp;: quittez complètement Claude Desktop (menu ou barre des tâches, pas seulement la fenêtre) et relancez-le. Aucun `uv` ni Python à installer. Si le problème persiste, ouvrez une [issue](https://github.com/pgchenu/Lex360/issues) en joignant le message d’erreur.
- **Les outils renvoient une erreur de jeton**&nbsp;: le message précise la cause (jeton absent, mal formé, expiré, refusé par Lexis&nbsp;360). Dans la plupart des cas, [renouvelez le jeton](#renouveler-le-jeton) en le collant en entier, sans autre texte.
- **«&nbsp;Impossible de vérifier le certificat de sécurité (TLS) de Lexis&nbsp;360&nbsp;»**&nbsp;: ce n’est pas votre jeton. Mettez d’abord Lex360 à jour (sur macOS, la version 0.4.0 utilisait une liste de certificats trop ancienne). Au bureau, un proxy d’entreprise ou un antivirus qui inspecte les connexions HTTPS peut aussi en être la cause&nbsp;: demandez à votre service informatique le fichier de certificat (`.pem`) de l’entreprise et le moyen de définir la variable d’environnement `SSL_CERT_FILE` avec son chemin, puis relancez Claude Desktop.
- **Le favori ne copie rien ou affiche «&nbsp;Aucun token&nbsp;»**&nbsp;: vous n’êtes pas connecté à Lexis&nbsp;360 dans cet onglet. Connectez-vous (y compris via votre université ou votre cabinet), attendez que la page s’affiche, puis cliquez à nouveau. Si rien ne se passe du tout, vérifiez que le code collé dans le favori commence par `javascript:` (voir l’étape 4), ou utilisez la méthode de la console.
- **Claude n’utilise pas Lexis 360**&nbsp;: vérifiez que l’extension est activée (page **Plug-ins**) et que Lex360 est coché dans les outils de la conversation. Demandez-le explicitement&nbsp;: «&nbsp;utilise Lexis&nbsp;360&nbsp;».
- **Ça marchait hier et plus aujourd’hui**&nbsp;: le jeton a probablement expiré (environ 24&nbsp;h). Sinon, Lexis&nbsp;360 a pu modifier son service&nbsp;: consultez les [releases](https://github.com/pgchenu/Lex360/releases) pour une mise à jour, ou ouvrez une [issue](https://github.com/pgchenu/Lex360/issues).
- **Lexis&nbsp;360 est souvent lent ou ne répond pas**&nbsp;: Lex360 tient un petit journal local de ses requêtes (`~/.lex360/requests.jsonl`, 500 lignes au plus)&nbsp;: durées, nombre de tentatives et résultats seulement, jamais de jeton, d’identifiant de document ni de terme de recherche. Joignez-le à votre [issue](https://github.com/pgchenu/Lex360/issues) si on vous le demande. Pour le désactiver, cochez «&nbsp;Désactiver le journal des requêtes&nbsp;» dans les réglages de Lex360 (bouton **«&nbsp;Configurer&nbsp;»**&#8239;; voir le [guide technique](docs/technique.md#journal-des-requêtes)).
- **Ce que Lex360 garde sur votre ordinateur**&nbsp;: pour éviter de redemander à Lexis&nbsp;360 un document déjà lu, Lex360 en garde une copie dans le fichier `~/.lex360/cache.sqlite3` (dans votre dossier personnel, 100&nbsp;Mo au plus), plus le plan des codes consultés dans le dossier `~/.lex360/cache/`. Le dossier `~/.lex360` et tous ses fichiers (copies, jeton en ligne de commande, journal) ne sont lisibles que par vous sur macOS (droits 0700/0600, resserrés automatiquement s’ils avaient été créés plus ouverts par une ancienne version)&#8239;; sous Windows, ils sont protégés par les droits de votre profil. Les copies se renouvellent d’elles-mêmes&nbsp;: un jour pour les codes et les lois, une semaine pour la doctrine, un mois pour les décisions, dix minutes pour les recherches. Rien n’est envoyé ailleurs&nbsp;; ces copies restent sur votre machine, pour votre seul usage, comme les documents que vous consultez sur le site. Si Lexis&nbsp;360 ne répond pas, Claude peut afficher une ancienne copie, toujours précédée de l’avertissement «&nbsp;⚠️ Lexis&nbsp;360 ne répond pas&nbsp;: version en cache du…&nbsp;». Pour tout effacer, demandez à Claude «&nbsp;vide le cache de Lex360&nbsp;» (outil `effacer_donnees_locales`&#8239;; Claude Desktop peut vous demander de confirmer), ou quittez Claude Desktop puis supprimez ce fichier (et, s’ils existent, `cache.sqlite3-wal` et `cache.sqlite3-shm` à côté) ainsi que le dossier `cache`&nbsp;; pour ne plus rien garder (ni copies ni plans de codes), cochez «&nbsp;Désactiver le cache local&nbsp;» dans les réglages de Lex360 (bouton **«&nbsp;Configurer&nbsp;»**&#8239;; voir le [guide technique](docs/technique.md#cache-disque)).
- **Un résultat semble faux ou incomplet**&nbsp;: Claude peut se tromper. Relisez toujours la source dans Lexis&nbsp;360 (voir l’[avertissement](README.md#avertissement)).
