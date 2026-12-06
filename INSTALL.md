# Guide d'installation détaillé : extension lex360 pour Claude Desktop

Ce guide complète le [README](README.md). Il détaille chaque étape. En cas de problème, voir la section [Dépannage](README.md#dépannage) du README.

## Prérequis

- [Claude Desktop](https://claude.ai/download) installé
- Un abonnement [Lexis 360 Intelligence](https://www.lexis360intelligence.fr/) actif

Rien d'autre à installer : ni Python, ni `uv`. Claude Desktop embarque son propre environnement d'exécution pour les extensions.

## Étape 1 : télécharger le fichier `.mcpb`

Récupérez le fichier `lex360-<version>.mcpb` (par exemple `lex360-0.4.0.mcpb`) dans les « Assets » de la [dernière version publiée](https://github.com/pgchenu/Lex360/releases/latest).

## Étape 2 : ouvrir la page Extensions de Claude Desktop

1. Ouvrez les **Paramètres** de Claude Desktop.
2. Dans la rubrique **Application de bureau** du menu de gauche, choisissez **Extensions**.
3. Cliquez sur **« Gérer »**.

L'ancienne entrée « Paramètres > Extensions » n'existe plus dans le menu des paramètres : passez bien par « Application de bureau ».

## Étape 3 : installer l'extension

1. **Glissez le fichier `.mcpb`** depuis votre dossier de téléchargements **sur la page Extensions** ouverte à l'étape précédente.
   - Variante : sur cette même page, « Paramètres avancés » > « Install Extension… » ouvre un sélecteur de fichier ; choisissez le fichier `.mcpb`.
2. Claude Desktop affiche un aperçu de l'extension et de ses outils. Cliquez **Installer**.

**Ce qui ne marche pas :**

- **Plug-ins > Ajouter > « Importer un plug-in »** refuse le fichier (« Seuls les fichiers .zip, .plugin, .skill et .md sont acceptés ») : les plug-ins sont un autre système.
- **Glisser le fichier dans la fenêtre de conversation** ne fait que le joindre au message.
- **Double-cliquer sur le fichier dans l'Explorateur Windows** ne fonctionne plus : Claude n'est pas associé à ce type de fichier et Windows demande avec quelle application l'ouvrir.

> Claude Desktop affiche un avertissement standard pour toutes les extensions locales (« L'installation donnera accès à tout ce qui se trouve sur votre ordinateur »). N'installez que des extensions dont vous avez confiance dans la source ; le code de celle-ci est public dans ce dépôt.

## Étape 4 : récupérer le token Lexis 360

Le « token » (jeton JWT) est la clé temporaire qui prouve à Lexis 360 que vous êtes connecté. Il est valable **24 heures**.

### Méthode recommandée : le bookmarklet

Un bookmarklet est un favori qui exécute un petit programme. Celui-ci copie votre token dans le presse-papiers en un clic.

1. Créez un nouveau favori dans votre navigateur, nommé « Lex360 token ».
2. Comme URL, collez exactement le code ci-dessous (également disponible dans [`bookmarklet.txt`](bookmarklet.txt)) :
   ```js
   javascript:(()=>{const H='lexis360intelligence.fr';if(!location.hostname.endsWith(H)){if(confirm('Ouvrir Lexis 360 ? (connectez-vous via votre portail puis recliquez sur ce favori)'))location.href='https://www.'+H+'/';return;}const t=localStorage.getItem('access_token');if(!t){alert('Aucun token. Connectez-vous d\'abord (portail universitaire le cas échéant), puis recliquez sur ce favori.');location.href='https://www.'+H+'/';return;}const c=t.replace(/^"|"$/g,'');navigator.clipboard.writeText(c).then(()=>alert('Token copié ('+c.length+' chars, finit par …'+c.slice(-12)+')'),()=>prompt('Copiez le token :',c));})();
   ```
3. Connectez-vous à [lexis360intelligence.fr](https://www.lexis360intelligence.fr/) (directement ou via votre portail, SSO, ENT).
4. Une fois la page Lexis 360 chargée, cliquez sur le favori : le token est copié dans le presse-papiers (une fenêtre le confirme).

Si vous cliquez sur le favori hors d'une session connectée, il vous redirige vers Lexis 360 pour vous reconnecter. Si la copie automatique est refusée par le navigateur, le token s'affiche dans une fenêtre pour que vous le copiiez à la main.

### Méthode alternative : la console du navigateur

1. Connectez-vous sur lexis360intelligence.fr.
2. Ouvrez la console (`F12` puis onglet **Console**).
3. Tapez `localStorage.getItem('access_token')` puis Entrée.
4. Copiez la valeur retournée (les guillemets éventuels sont retirés automatiquement).

## Étape 5 : coller le token dans l'extension

Après l'installation, Claude Desktop vous demande le token. Si ce n'est pas le cas, ouvrez les réglages de l'extension sur la page Extensions (bouton **Configurer** ou équivalent). Collez le token (`Ctrl+V` / `Cmd+V`) dans le champ « Token JWT Lexis 360 » et cliquez **Enregistrer**. Le champ est masqué : c'est normal.

## Étape 6 : vérifier l'activation

Une fois installée, l'extension apparaît dans la page **Plug-ins** de Claude Desktop (c'est aussi là qu'on la désinstalle). Vérifiez qu'elle est activée.

Dans une conversation, vérifiez que l'extension Lex360 est bien cochée parmi les outils disponibles, puis posez une question.

![Exemple d'utilisation dans Claude](screenshots/screenshot9.png)

![Exemple d'utilisation dans Claude](screenshots/screenshot9.png)

---

## Dépannage

- **« Extensions » n'apparaît pas dans les paramètres** : il faut Claude Desktop (Windows ou macOS), pas la version web. Dans une organisation Team ou Enterprise, les administrateurs peuvent désactiver les extensions ; contactez-les.
- **Le fichier est refusé, simplement joint à la conversation, ou Windows demande avec quelle application l'ouvrir** : voir « Ce qui ne marche pas » à l'étape 3.
- **L'extension ne démarre pas** : quittez complètement Claude Desktop (menu ou barre des tâches, pas seulement la fenêtre) et relancez-le. Aucun `uv` à installer. Autres cas : voir le [Dépannage du README](README.md#dépannage).

## Renouveler le token

Le token expire après **24 heures**. Quand l'extension signale un problème de jeton (l'extension indique si le token est absent, mal formé, expiré ou refusé), il faut le renouveler.

1. Connectez-vous à Lexis 360 et cliquez sur le bookmarklet (étape 4) pour copier un nouveau token.
2. Dans **Paramètres > Application de bureau > Extensions**, ouvrez les réglages de Lexis 360 Intelligence (bouton **Configurer** ou équivalent).
3. Collez le nouveau token dans le champ et cliquez **Enregistrer**. L'extension prend le nouveau token en compte ; si une conversation en cours ne le voit pas, ouvrez une nouvelle conversation ou relancez Claude Desktop.
