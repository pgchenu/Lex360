# Guide d'installation détaillé : extension lex360 pour Claude Desktop

Ce guide complète le [README](README.md). Il détaille chaque étape. En cas de problème, voir la section [Dépannage](README.md#dépannage) du README.

## Prérequis

- [Claude Desktop](https://claude.ai/download) installé
- Un abonnement [Lexis 360 Intelligence](https://www.lexis360intelligence.fr/) actif
- L'outil gratuit [`uv`](https://docs.astral.sh/uv/) (voir ci-dessous)

### Installer `uv`

L'extension est écrite en Python et se lance avec `uv`, qui télécharge lui-même la bonne version de Python et les dépendances au premier démarrage. Si `uv` n'est pas installé, l'extension ne démarre pas.

- **Windows** : ouvrez PowerShell et exécutez
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS** : ouvrez le Terminal et exécutez
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```
  (ou `brew install uv` si vous utilisez Homebrew)

Puis **quittez complètement Claude Desktop et relancez-le** pour qu'il retrouve `uv`. Autres méthodes d'installation : [documentation officielle de uv](https://docs.astral.sh/uv/getting-started/installation/).

## Étape 1 : télécharger le fichier `.mcpb`

Récupérez `lex360-0.3.0.mcpb` (ou la version la plus récente) depuis les [releases](https://github.com/pgchenu/Lex360/releases).

## Étape 2 : ouvrir les extensions de Claude Desktop

Dans Claude Desktop, allez dans **Paramètres > Extensions** (rubrique « Application bureau »). La zone de dépôt est en bas de la page :

> *Glisser les fichiers .MCPB ou .DXT ici pour les installer.*

![Page Extensions de Claude Desktop](screenshots/screenshot3.png)

## Étape 3 : installer l'extension

Glissez le fichier `lex360-0.3.0.mcpb` dans la zone de dépôt (ou double-cliquez dessus). Claude Desktop affiche un aperçu de l'extension et de ses 12 outils. Cliquez **Installer**.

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

Après l'installation, Claude Desktop vous demande le token. Collez-le (`Ctrl+V` / `Cmd+V`) dans le champ « Token JWT Lexis 360 » et cliquez **Enregistrer**. Le champ est masqué : c'est normal.

## Étape 6 : vérifier l'activation

L'extension doit afficher **Activé** (interrupteur bleu).

![Extension activée](screenshots/screenshot6.png)

Dans une conversation, vérifiez que l'extension Lex360 est bien cochée parmi les outils disponibles, puis posez une question.

![Exemple d'utilisation dans Claude](screenshots/screenshot9.png)

---

## Renouveler le token

Le token expire après **24 heures**. Quand l'extension signale un problème de jeton (l'extension indique si le token est absent, mal formé, expiré ou refusé), il faut le renouveler.

1. Connectez-vous à Lexis 360 et cliquez sur le bookmarklet (étape 4) pour copier un nouveau token.
2. Dans **Paramètres > Extensions**, cliquez **Configurer** à côté de Lexis 360 Intelligence.

   ![Bouton Configurer dans la liste des extensions](screenshots/screenshot7.png)

3. Collez le nouveau token dans le champ et cliquez **Enregistrer**. L'extension prend le nouveau token en compte ; si une conversation en cours ne le voit pas, ouvrez une nouvelle conversation ou relancez Claude Desktop.
