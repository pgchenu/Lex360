# Utiliser Lex360 dans Claude Code, Mistral Vibe et les autres clients MCP

Lex360 n’est pas réservé à Claude Desktop. C’est un **serveur MCP** standard (le protocole qui permet à un assistant d’IA d’utiliser des outils externes)&nbsp;: tout logiciel compatible MCP peut s’en servir, et en particulier les **agents en ligne de commande** comme [Claude Code](https://code.claude.com/docs) ou [Mistral Vibe](https://docs.mistral.ai/vibe/).

Le principe est le même partout&nbsp;: le client lance Lex360 avec `uvx`, directement depuis GitHub, sans rien cloner ni installer d’autre que `uv`, et lui transmet votre jeton Lexis&nbsp;360 dans la **variable d’environnement `LEX_TOKEN`**. C’est la méthode recommandée pour ces clients.

Vous utilisez Claude Desktop&nbsp;? Ce guide ne vous concerne pas&nbsp;: suivez le [README](../README.md) et [INSTALL.md](../INSTALL.md).

## Sommaire

1. [Le plus simple&nbsp;: laisser votre agent l’installer](#le-plus-simple-laisser-votre-agent-linstaller)
2. [Ce qu’il faut](#ce-quil-faut)
3. [Comment Lex360 est lancé](#comment-lex360-est-lancé)
4. [Mises à jour](#mises-à-jour)
5. [Mettre le jeton dans `LEX_TOKEN`](#mettre-le-jeton-dans-lex_token)
6. [Claude Code](#claude-code)
7. [Mistral Vibe](#mistral-vibe)
8. [Autres clients MCP](#autres-clients-mcp)
9. [Protéger le jeton](#protéger-le-jeton)
10. [Dépannage](#dépannage)
11. [Instructions pour les agents](#instructions-pour-les-agents)

## Le plus simple&nbsp;: laisser votre agent l’installer

Claude Code, Mistral Vibe et les autres agents en ligne de commande savent installer un serveur MCP eux-mêmes. Ouvrez votre agent et copiez-lui cette demande&nbsp;:

> Installe le serveur MCP Lex360 depuis https://github.com/pgchenu/Lex360 en suivant la section « Instructions pour les agents » de docs/agents-cli.md.

L’agent ajoute Lex360 à sa configuration et vérifie qu’il démarre. **Le jeton, c’est vous qui le fournissez**, pas l’agent&nbsp;: il vous dira quoi faire (en résumé&nbsp;: [copier le jeton dans `LEX_TOKEN`](#mettre-le-jeton-dans-lex_token), puis relancer l’agent).

**Ne collez jamais le jeton dans la conversation avec l’agent**&nbsp;: tout ce que vous y tapez est envoyé au fournisseur du modèle (Anthropic, Mistral…). Si un agent vous le demande, refusez.

La suite de ce guide décrit les mêmes étapes à la main.

## Ce qu’il faut

- Un **abonnement actif à Lexis 360 Intelligence**.
- Le client de votre choix, déjà installé et fonctionnel (Claude Code, Mistral Vibe…).
- **`uv`**, l’outil qui télécharge et lance Lex360 (contrairement à Claude Desktop, les agents en ligne de commande ne l’embarquent pas)&nbsp;: voir la [page d’installation de uv](https://docs.astral.sh/uv/getting-started/installation/). Vérifiez dans un terminal que `uvx --version` affiche un numéro de version.
- Le **favori «&nbsp;Lex360 token&nbsp;»** pour copier votre jeton&nbsp;: sa création est décrite à l’[étape 4 d’INSTALL.md](../INSTALL.md#étape-4-récupérer-le-jeton-lexis-360). Inutile de télécharger le fichier `.mcpb`&nbsp;: il ne sert qu’à Claude Desktop.

## Comment Lex360 est lancé

Le client lance cette commande&nbsp;:

```bash
uvx --from git+https://github.com/pgchenu/Lex360 lex360-mcp
```

Rien à cloner, rien d’autre à installer&nbsp;: `uvx` récupère Lex360 sur GitHub et le garde en cache sur votre ordinateur.

- **Le premier lancement** télécharge et prépare Lex360&nbsp;: environ 4 à 5&nbsp;secondes.
- **Les lancements suivants** réutilisent le cache, sans tout retélécharger&nbsp;: environ 1&nbsp;seconde, le temps d’une vérification rapide auprès de GitHub. GitHub doit donc être joignable au démarrage du client.

## Mises à jour

**Rien à faire&nbsp;:** à chaque lancement, `uvx` vérifie si Lex360 a changé sur GitHub et, si c’est le cas, récupère la nouvelle version (ce lancement-là prend quelques secondes de plus). Relancer le client suffit donc à passer à la dernière version. Les bibliothèques dont Lex360 dépend (`curl_cffi`, `mcp`…) sont installées aux versions exactes fixées par Lex360, et ne changent qu’avec lui (voir [Versions des dépendances](../README.md#versions-des-dépendances)).

Lex360 signale aussi les nouvelles versions publiées, à la fin d’une réponse («&nbsp;Une nouvelle version de Lex360 est disponible…&nbsp;»). L’avis parle du fichier `.mcpb` de Claude Desktop&nbsp;: avec un agent en ligne de commande, ignorez cette partie et relancez simplement votre client.

**Figer une version (facultatif).** Pour utiliser exactement une version publiée, et ne changer qu’au moment choisi, ajoutez `@v` et son numéro à l’adresse dans la configuration du client. Par exemple, pour la version actuelle&nbsp;:

```bash
uvx --from git+https://github.com/pgchenu/Lex360@v0.5.1 lex360-mcp
```

Les mises à jour ne sont alors plus automatiques&nbsp;: quand Lex360 annonce une nouvelle version, remplacez le numéro par le nouveau (liste sur la page des [releases](https://github.com/pgchenu/Lex360/releases))&#8239;; votre agent peut le faire pour vous («&nbsp;passe Lex360 à la dernière version publiée&nbsp;»).

Si jamais une mise à jour ne semble pas prise en compte, videz le cache de Lex360 puis relancez le client (le lancement suivant retélécharge Lex360)&nbsp;:

```bash
uv cache clean lex360
```

## Mettre le jeton dans `LEX_TOKEN`

Connectez-vous à [lexis360intelligence.fr](https://www.lexis360intelligence.fr/) et cliquez sur le favori «&nbsp;Lex360 token&nbsp;»&nbsp;: le jeton est dans le presse-papiers. Puis, **dans le terminal d’où vous lancerez votre client**&nbsp;:

```bash
# macOS : lit directement le presse-papiers
export LEX_TOKEN="$(pbpaste)"

# macOS ou Linux : collez le jeton puis Entrée (rien ne s’affiche, c’est normal)
read -rs LEX_TOKEN && export LEX_TOKEN
```

```powershell
# Windows (PowerShell) : lit directement le presse-papiers
$env:LEX_TOKEN = Get-Clipboard
```

Ces méthodes évitent que le jeton apparaisse à l’écran ou dans l’historique du terminal. La variable ne vaut que pour **ce terminal**, jusqu’à sa fermeture&nbsp;: c’est voulu, puisque le jeton expire environ 24&nbsp;h après sa création.

Pour vérifier le jeton, passez par votre client une fois Lex360 configuré (voir ci-dessous)&nbsp;: demandez-lui par exemple «&nbsp;Cherche “responsabilité contractuelle” avec l’outil rechercher de Lex360, 3 résultats&nbsp;». Des résultats s’affichent&nbsp;: le jeton est bon. Sinon, le message d’erreur indique la cause (jeton absent, mal formé, expiré ou refusé).

## Claude Code

### Ajouter Lex360

```bash
claude mcp add -e 'LEX_TOKEN=${LEX_TOKEN}' --scope user --transport stdio lex360 \
  -- uvx --from git+https://github.com/pgchenu/Lex360 lex360-mcp
```

Copiez-la telle quelle&nbsp;: l’ordre compte (si `lex360` suit directement `-e …`, Claude Code le prend pour une seconde variable et refuse la commande). Ce que fait chaque morceau&nbsp;:

- `-e 'LEX_TOKEN=${LEX_TOKEN}'`&nbsp;: **gardez les guillemets simples**. Ils font enregistrer la référence `${LEX_TOKEN}`, et non le jeton lui-même&nbsp;: Claude Code la remplace, à chaque lancement du serveur, par la valeur de `LEX_TOKEN` dans le terminal d’où vous avez lancé `claude`. Le jeton n’est donc écrit dans aucun fichier, et cette commande peut être lancée avant même d’avoir un jeton.
- `--scope user`&nbsp;: Lex360 est disponible dans tous vos projets. La configuration est enregistrée dans votre fichier personnel `~/.claude.json`, jamais dans le dossier du projet.
- `--`&nbsp;: sépare les options de Claude Code de la commande qui lance le serveur.

### Lancer et vérifier

Dans un terminal où `LEX_TOKEN` est définie ([voir ci-dessus](#mettre-le-jeton-dans-lex_token)), lancez `claude`, puis tapez `/mcp`&nbsp;: Lex360 doit apparaître comme connecté. Hors session, `claude mcp list` donne la même information (ligne `lex360` terminée par `✔ Connected`, si la commande est lancée depuis un dossier où vous utilisez déjà Claude Code). «&nbsp;Connecté&nbsp;» signifie que le serveur a démarré, pas encore que le jeton est valide&nbsp;: posez une première question («&nbsp;Avec Lexis&nbsp;360, quels arrêts récents citent l’article 1240 du Code civil&#8239;?&nbsp;»).

### Renouveler le jeton (chaque jour)

Le serveur reçoit le jeton au moment où il démarre&#8239;; le bouton «&nbsp;Reconnect&nbsp;» de `/mcp` lui redonnerait l’ancienne valeur. Pour passer à un nouveau jeton&nbsp;:

1. Quittez Claude Code.
2. Copiez un nouveau jeton avec le favori et redéfinissez `LEX_TOKEN` (même commande que [ci-dessus](#mettre-le-jeton-dans-lex_token)).
3. Relancez `claude --continue` pour reprendre la conversation là où elle en était.

Raccourci sur macOS, juste après avoir cliqué sur le favori&nbsp;: `LEX_TOKEN="$(pbpaste)" claude --continue`.

### Partager la configuration avec une équipe (`.mcp.json`)

Pour que Lex360 soit proposé à tous ceux qui travaillent sur un dépôt, ajoutez-le au fichier `.mcp.json` du projet, **toujours avec la référence `${LEX_TOKEN}` et jamais avec un jeton**&nbsp;: ce fichier est fait pour être commité. Chacun fournit alors son propre jeton dans son terminal.

```json
{
  "mcpServers": {
    "lex360": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/pgchenu/Lex360", "lex360-mcp"],
      "env": { "LEX_TOKEN": "${LEX_TOKEN}" }
    }
  }
}
```

Référence&nbsp;: [documentation MCP de Claude Code](https://code.claude.com/docs/en/mcp).

## Mistral Vibe

### Une différence importante

Mistral Vibe **ne transmet pas** les variables de votre terminal aux serveurs MCP et ne remplace pas `${LEX_TOKEN}` dans sa configuration (constaté avec Vibe 3.2.3&nbsp;: le serveur ne reçoit que `PATH`, `HOME`, `USER`, `SHELL` et `LOGNAME`). Le jeton doit donc figurer **en clair** dans la table `env` du serveur, dans votre configuration **personnelle** `~/.vibe/config.toml`.

### Ajouter Lex360

Après avoir défini `LEX_TOKEN` dans le terminal (voir [ci-dessus](#mettre-le-jeton-dans-lex_token)), lancez&nbsp;:

```bash
vibe mcp add lex360 --transport stdio --command uvx \
  --arg=--from --arg git+https://github.com/pgchenu/Lex360 --arg lex360-mcp \
  --env "LEX_TOKEN=$LEX_TOKEN"
```

Ici, les guillemets sont doubles&nbsp;: le terminal remplace `$LEX_TOKEN` par le jeton, que Vibe enregistre. Notez `--arg=--from`, avec le signe `=`&nbsp;: sans lui, Vibe prend `--from` pour une de ses propres options et refuse la commande.

La commande ajoute ceci à `~/.vibe/config.toml` (vous pouvez aussi l’y écrire à la main)&nbsp;:

```toml
[[mcp_servers]]
name = "lex360"
transport = "stdio"
command = "uvx"
args = [
    "--from",
    "git+https://github.com/pgchenu/Lex360",
    "lex360-mcp",
]

[mcp_servers.env]
LEX_TOKEN = "eyJ...votre-jeton..."
```

Gardez cette configuration dans `~/.vibe/config.toml`&nbsp;: **ne la mettez pas dans le `.vibe/config.toml` d’un projet**, qui risquerait d’être commité avec le jeton.

### Vérifier

Lancez `vibe`, puis tapez `/mcp`&nbsp;: Lex360 doit figurer dans la liste des serveurs, et `/mcp lex360` affiche ses 19 outils. Posez ensuite une première question en mentionnant Lexis&nbsp;360, par exemple «&nbsp;Cherche “responsabilité du fait des choses” avec l’outil rechercher de Lex360, 3 résultats&nbsp;».

Bon à savoir&nbsp;: Vibe 3.2.3 regroupe les outils de Lex360 dans un connecteur `mcp_lex360` (l’agent les trouve, puis appelle par exemple `mcp_lex360.rechercher`)&#8239;; dans la configuration, les réglages par outil gardent la forme `lex360_<outil>`. Pour que Vibe ne demande pas d’autorisation à chaque recherche, vous pouvez ajouter à `~/.vibe/config.toml`&nbsp;:

```toml
[tools.lex360_rechercher]
permission = "always"
```

### Renouveler le jeton (chaque jour)

1. Copiez un nouveau jeton avec le favori.
2. Ouvrez `~/.vibe/config.toml` dans un éditeur de texte et remplacez la valeur de `LEX_TOKEN`, sous `[mcp_servers.env]`, par le nouveau jeton, entre guillemets. Enregistrez. (Autre possibilité&nbsp;: `vibe mcp remove lex360`, puis la commande ci-dessus.)
3. Relancez Vibe (`vibe --continue` reprend la dernière conversation).

Référence&nbsp;: [documentation MCP de Mistral Vibe](https://docs.mistral.ai/vibe/code/cli/mcp-servers).

## Autres clients MCP

Cursor, VS Code, Codex CLI, Gemini CLI, Cline, Windsurf… acceptent tous un serveur MCP «&nbsp;stdio&nbsp;» local. Les informations à leur donner sont toujours les mêmes&nbsp;:

- **commande**&nbsp;: `uvx`
- **arguments**&nbsp;: `--from`, `git+https://github.com/pgchenu/Lex360`, `lex360-mcp`
- **variable d’environnement**&nbsp;: `LEX_TOKEN`, avec votre jeton

Beaucoup de clients reprennent ce format `mcpServers`&nbsp;:

```json
{
  "mcpServers": {
    "lex360": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/pgchenu/Lex360", "lex360-mcp"],
      "env": { "LEX_TOKEN": "${LEX_TOKEN}" }
    }
  }
}
```

Le nom du fichier et la gestion des variables changent d’un client à l’autre&nbsp;: certains transmettent l’environnement du terminal, d’autres remplacent `${LEX_TOKEN}` (parfois avec une autre syntaxe), d’autres encore, comme Vibe, exigent la valeur en clair. Consultez la documentation de votre client, et gardez le jeton dans sa configuration **personnelle**, jamais dans celle d’un projet. Si le client ne trouve pas `uvx` (applications lancées hors d’un terminal), indiquez le chemin complet, donné par `command -v uvx` (macOS, Linux) ou `where.exe uvx` (Windows).

Un serveur MCP **OpenLégi** (Légifrance : codes, législation, jurisprudence — sans doctrine ni annotations LexisNexis) se configure exactement de la même façon dans le même client et complète bien Lex360 comme **repli** lorsque Lexis est indisponible : en cas d’échec d’un outil Lex360, l’agent vous le signale et peut interroger OpenLégi en attendant.

## Protéger le jeton

Le jeton donne accès à votre compte Lexis&nbsp;360 pendant environ 24&nbsp;h.

- **Ne le collez pas dans la conversation avec l’agent**&nbsp;: tout ce que vous y tapez est envoyé au fournisseur du modèle. Le jeton se met dans la variable d’environnement ou dans la configuration personnelle du client, toujours par vous-même, jamais dans le prompt.
- **Ne le commitez jamais.** Dans un fichier destiné à être partagé (`.mcp.json`, configuration de projet), n’écrivez que la référence `${LEX_TOKEN}`. Les configurations personnelles (`claude mcp add --scope user`, `~/.vibe/config.toml`) restent hors de vos dépôts.

Voir aussi l’[avertissement](../README.md#avertissement) du README (secret professionnel, conditions d’utilisation de Lexis&nbsp;360).

## Dépannage

- **`✘ Failed to connect` ou serveur qui ne démarre pas**&nbsp;: vérifiez que `uvx --version` fonctionne dans un terminal&#8239;; si `uv` vient d’être installé, ouvrez un nouveau terminal. Au tout premier lancement, la préparation (4 à 5&nbsp;secondes) peut, sur une connexion lente, dépasser le délai d’attente du client&nbsp;: relancez simplement le client, le cache est alors prêt (dans Claude Code, `/mcp` puis «&nbsp;Reconnect&nbsp;» suffit). Vérifiez aussi que GitHub est joignable (réseau, proxy, VPN)&nbsp;: `uvx` le contacte à chaque lancement.
- **«&nbsp;Aucun jeton Lexis 360 trouvé… variable LEX_TOKEN absente&nbsp;» ou «&nbsp;non remplie&nbsp;»**&nbsp;: le serveur n’a pas reçu de jeton. Avec Claude Code, `LEX_TOKEN` n’était pas définie dans le terminal où vous avez lancé `claude`&nbsp;: définissez-la et relancez `claude`. Avec Vibe, la table `[mcp_servers.env]` manque ou contient `${LEX_TOKEN}` au lieu du jeton. Le message parle aussi des réglages de Claude Desktop&nbsp;: ignorez cette partie.
- **Jeton expiré ou refusé**&nbsp;: renouvelez-le ([Claude Code](#renouveler-le-jeton-chaque-jour), [Vibe](#renouveler-le-jeton-chaque-jour-1)).
- **L’agent n’utilise pas Lexis&nbsp;360**&nbsp;: demandez-le explicitement («&nbsp;utilise Lexis&nbsp;360&nbsp;», «&nbsp;appelle l’outil guide de lex360&nbsp;»).
- **Besoin des détails techniques d’une erreur**&nbsp;: ajoutez la variable `LEX360_DEBUG=1` à côté de `LEX_TOKEN` (option `-e` de `claude mcp add`, ou table `[mcp_servers.env]` de Vibe). Voir [Débogage des erreurs](technique.md#débogage-des-erreurs).
- **Erreurs répétées, lenteurs, signaler un problème**&nbsp;: demandez à l’agent «&nbsp;lance le diagnostic Lex360&nbsp;» (outil `diagnostic`&nbsp;: jeton, connexion à Lexis&nbsp;360, certificats, statistiques des dernières requêtes, avec l’action à faire), puis, si le problème persiste, «&nbsp;signale le problème&nbsp;» (outil `signaler_probleme`&nbsp;: lien vers une [issue](https://github.com/pgchenu/Lex360/issues) GitHub pré-remplie, que vous relisez et soumettez vous-même). Ni jeton ni identifiant de document dans le rapport. Hors agent, le même rapport s’obtient avec `uvx --from git+https://github.com/pgchenu/Lex360 lex360 diagnostic`. Voir [Diagnostic et signalement](technique.md#diagnostic-et-signalement).

Pour les autres cas, voir le [dépannage d’INSTALL.md](../INSTALL.md#dépannage) ou ouvrez une [issue](https://github.com/pgchenu/Lex360/issues) en joignant le message d’erreur.

## Instructions pour les agents

Cette section s’adresse à l’agent (Claude Code, Mistral Vibe…) à qui l’utilisateur a demandé d’installer Lex360. Suivez ces étapes dans l’ordre, en montrant chaque commande avant de la lancer. Ne clonez pas le dépôt&nbsp;: Lex360 est lancé par `uvx` depuis GitHub.

**Règles sur le jeton, sans exception.** Le jeton Lexis&nbsp;360 est un secret qui donne accès au compte de l’utilisateur.

- Ne demandez **jamais** à l’utilisateur de coller le jeton dans la conversation (elle est transmise au fournisseur du modèle). S’il le colle quand même, ne le répétez pas, ne l’utilisez pas, et conseillez-lui d’en générer un nouveau.
- N’affichez jamais le jeton&nbsp;: pas de `echo $LEX_TOKEN`, pas de `env`/`printenv` complet, pas de lecture de la table `env` de `~/.vibe/config.toml` ni du dossier `~/.lex360/`. Pour savoir si la variable est définie&nbsp;: `test -n "$LEX_TOKEN" && echo "LEX_TOKEN définie" || echo "LEX_TOKEN absente"`.
- N’écrivez jamais le jeton dans un fichier, et en particulier dans un fichier du projet ou destiné à être commité (`.mcp.json`, `.vibe/config.toml` du projet, `.env`…). C’est l’utilisateur qui fournit le jeton, lui-même, hors de la conversation.

**Étapes.**

1. **Client.** Déterminez dans quel client vous tournez (Claude Code&nbsp;: commande `claude`&#8239;; Mistral Vibe&nbsp;: commande `vibe`). En cas de doute, demandez.
2. **uv.** `uvx --version`. S’il manque, proposez à l’utilisateur la méthode d’installation officielle (https://docs.astral.sh/uv/getting-started/installation/) et attendez son accord avant de l’exécuter.
3. **Déclarer le serveur, sans jeton.**
   - Claude Code&nbsp;: `claude mcp add -e 'LEX_TOKEN=${LEX_TOKEN}' --scope user --transport stdio lex360 -- uvx --from git+https://github.com/pgchenu/Lex360 lex360-mcp` (guillemets simples obligatoires&nbsp;: c’est la référence `${LEX_TOKEN}` qui est enregistrée, pas une valeur&#8239;; ne pas changer l’ordre des options). Si un serveur `lex360` existe déjà&nbsp;: `claude mcp remove lex360 --scope user` d’abord.
   - Mistral Vibe&nbsp;: `vibe mcp add lex360 --transport stdio --command uvx --arg=--from --arg git+https://github.com/pgchenu/Lex360 --arg lex360-mcp` (sans `--env`&#8239;; `--arg=--from` avec le signe `=`). Si un serveur `lex360` existe déjà&nbsp;: `vibe mcp remove lex360` d’abord.
   - Autre client&nbsp;: commande `uvx`, arguments `--from git+https://github.com/pgchenu/Lex360 lex360-mcp`, variable `LEX_TOKEN` (section [Autres clients MCP](#autres-clients-mcp)), dans la configuration **personnelle** de l’utilisateur.
4. **Vérifier ce qui peut l’être sans jeton.** Claude Code&nbsp;: `claude mcp get lex360` doit afficher la commande `uvx`, les arguments `--from git+https://github.com/pgchenu/Lex360 lex360-mcp` et `LEX_TOKEN=${LEX_TOKEN}`. Vibe&nbsp;: la table `[[mcp_servers]]` nommée `lex360` est présente dans `~/.vibe/config.toml`. Les outils Lex360 n’apparaîtront qu’après le redémarrage du client.
5. **Passer la main à l’utilisateur.** Terminez par ces consignes, adaptées à son client (renvoyez vers les sections de ce guide)&nbsp;:
   - récupérer le jeton avec le favori «&nbsp;Lex360 token&nbsp;» ([INSTALL.md, étape 4](../INSTALL.md#étape-4-récupérer-le-jeton-lexis-360))&#8239;;
   - Claude Code&nbsp;: quitter, définir `LEX_TOKEN` dans le terminal ([section](#mettre-le-jeton-dans-lex_token)), relancer `claude --continue`, puis `/mcp`&#8239;;
   - Vibe&nbsp;: ajouter lui-même, dans `~/.vibe/config.toml` et sous le serveur `lex360`, une table `[mcp_servers.env]` contenant `LEX_TOKEN = "…"` (ou, dans son propre terminal après avoir défini `LEX_TOKEN`&nbsp;: `vibe mcp remove lex360` puis la commande avec `--env` de la [section Mistral Vibe](#ajouter-lex360-1)), puis relancer `vibe --continue` et `/mcp lex360`&#8239;;
   - le jeton expire au bout d’environ 24&nbsp;h&nbsp;: le renouveler chaque jour de la même façon&#8239;;
   - les mises à jour de Lex360 sont automatiques au lancement suivant du client ([Mises à jour](#mises-à-jour)).
6. **Après le redémarrage**, si l’utilisateur vous le demande&nbsp;: appelez l’outil `rechercher` de Lex360 (dans Vibe&nbsp;: `mcp_lex360.rechercher`&#8239;; par exemple `requete="responsabilité contractuelle"`, `limite=3`&#8239;; l’outil `guide`, lui, ne contacte pas Lexis&nbsp;360 et ne prouve rien sur le jeton). Des résultats confirment que tout fonctionne&#8239;; un message «&nbsp;Aucun jeton&nbsp;», «&nbsp;expiré&nbsp;» ou «&nbsp;refusé&nbsp;» renvoie à la [section Dépannage](#dépannage).
