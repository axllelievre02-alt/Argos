# ARGOS — V1, V2 contrôlée et V3 en cours

ARGOS est un assistant personnel local, conçu pour rester indépendant du modèle de langage utilisé. Cette première version propose des conversations séparées, une mémoire de profil contrôlable, une base de connaissances locale et des modes de réponse.

## Prérequis

- Python 3.10 ou plus récent
- [Ollama](https://ollama.com/) installé et démarré
- Au moins un modèle Ollama téléchargé (par exemple `qwen3:4b` ou `qwen2.5`)

Le serveur utilise la bibliothèque standard de Python. La recherche Web demande le paquet gratuit `ddgs`, déclaré dans `requirements.txt`.

## Démarrer ARGOS

À la racine du projet :

```powershell
python -m pip install -r requirements.txt
python -m argos
```

### Lancer avec l’application Windows

Après avoir installé Python, les dépendances et Ollama, tu peux compiler l’application:

```powershell
.\build_exe.ps1
```

Le fichier `Argos.exe` est ensuite créé à la racine du projet. Un double-clic démarre Ollama avec le cache portable quand nécessaire, ouvre l’interface sur `http://127.0.0.1:8765` et utilise :

- `data/argos.sqlite3` pour les données ;
- `models/ollama/` pour Ollama ;
- `models/whisper/` pour Whisper ;
- la racine du projet comme dossier autorisé.

L’exécutable embarque Python et les bibliothèques ARGOS, mais Ollama doit rester installé sur l’ordinateur. `Argos.exe` peut être transporté avec le dossier du projet, mais pas séparément sans ses dossiers `data/`, `models/` et `web/`.

L'interface s'ouvre sur `http://127.0.0.1:8765`. Si plusieurs modèles sont présents, le premier est sélectionné au démarrage ; tu peux ensuite choisir un autre modèle dans l'interface. Pour installer un modèle d'exemple dans Ollama :

```powershell
ollama pull qwen2.5
```

ARGOS signale dans l'interface si Ollama est inaccessible ou si aucun modèle n'est téléchargé.

## Configuration facultative

Les paramètres peuvent être définis avec des variables d'environnement :

- `ARGOS_PORT` : port HTTP (8765 par défaut)
- `ARGOS_OLLAMA_URL` : URL du serveur Ollama (http://127.0.0.1:11434 par défaut)
- `ARGOS_MODEL` : modèle initial (qwen2.5 par défaut)
- `ARGOS_DATABASE` : chemin de la base SQLite locale (data/argos.sqlite3 par défaut)
- `ARGOS_WORKSPACE` : dossier local autorisé aux outils de fichiers (racine du projet par défaut ; le dossier doit déjà exister)
- `ARGOS_MODELS` : dossier portable des modèles (models/ par défaut)
- `ARGOS_OLLAMA_MODELS` : dossier du cache Ollama (models/ollama/ par défaut)
- `ARGOS_WHISPER_MODELS` : dossier du modèle Whisper (models/whisper/ par défaut)

Exemple PowerShell :

```powershell
$env:ARGOS_MODEL = "qwen2.5:7b"
python -m argos
```

### Mode portable sur clé USB

ARGOS peut être transporté avec ses données dans la racine du projet. Le dossier [models/](models/) sépare les modèles Ollama, le modèle Whisper et le manifeste [portable-models.json](models/portable-models.json). Sur Windows, démarre avec `Argos-portable.bat` ou :

```powershell
.\start-portable.ps1
```

Le launcher place automatiquement Ollama sur `models/ollama`, Whisper sur `models/whisper`, la base SQLite sur `data/argos.sqlite3` et le dossier autorisé sur la racine portable. Le dossier portatif utilise des chemins absolus recalculés sur la lettre de lecteur actuelle. Les modèles déjà présents sur l’hôte sont synchronisés automatiquement vers les dossiers du projet avant chaque lancement. Tous les fichiers Ollama et Whisper utiles doivent donc se trouver sous `models/`; ne configure pas un sous-dossier en dehors de cette arborescence pour un modèle destiné à être transporté.

Pour importer les modèles déjà installés sur l’ordinateur hôte dans le dossier portable :

```powershell
.\start-portable.ps1 -ImportHostModels
```

Cette commande copie la base Ollama depuis `%OLLAMA_MODELS%` ou `%USERPROFILE%\.ollama\models`. Elle peut prendre du temps et dépasse la capacité de certains supports. Pour télécharger explicitement les modèles spécialisés listés dans le manifeste :

```powershell
.\start-portable.ps1 -PullExpected
```

ARGOS ne télécharge aucun modèle automatiquement. Aucun modèle ni aucune base n’est envoyé à un serveur distant par ce lancement; les réglages Ollama/ARGOS restent locaux sauf si `ARGOS_OLLAMA_URL` est modifié. Python, Ollama et les dépendances doivent être disponibles sur l’ordinateur utilisé ou être ajoutés dans une distribution complète. Pour transporter un modèle Ollama existant, arrête la copie pendant qu’Ollama ne modifie pas son cache.

### Interface circulaire 2

Le démarrage peut afficher l’interface **2**, avec une sphère sombre animée inspirée des assistants fictifs et sans menu détaillé. La préférence est conservée dans SQLite. Cette vue propose une zone de saisie, un microphone local via Whisper et un bouton pour ouvrir l’interface **1**.

Depuis la vue 2 ou 1, la commande vocale ou textuelle `Passe sur l'interface 1` affiche immédiatement les onglets, missions, fichiers et outils détaillés. `Passe sur l'interface 2` restaure la vue circulaire. Cette commande change uniquement l’affichage; elle ne change pas les modes temporairement actifs ni les modèles spécialistes.

### Recherche intelligente par défaut

Pour une demande d’information, ARGOS consulte d’abord les connaissances locales pertinentes. Si elles ne couvrent pas suffisamment la question, il lance automatiquement une recherche Web et joint les sources utilisées à sa réponse. Le commutateur **Recherche intelligente** est activé par défaut, mais peut être désactivé pour un message. Cocher explicitement une recherche via l’API (`web_search: true`) force la consultation du Web, y compris si une connaissance locale correspond.

### Voix locale de l’interface 2

Après chaque réponse, l’interface circulaire utilise la synthèse vocale du navigateur. ARGOS choisit d’abord une voix française locale masculine, avec préférence pour **Microsoft Paul** sur Windows, puis applique un débit lent et une hauteur grave pour obtenir un timbre posé. La voix reste locale et ne transmet pas le texte à un service externe. Le bouton **Voix ARGOS active/coupée** permet d’interrompre immédiatement la lecture; le réglage est conservé dans le navigateur. Si aucune voix française n’est disponible, ARGOS utilise la meilleure voix locale du système.

## Fonctionnalités V1

- Conversation en français avec historique conservé dans SQLite
- Plusieurs conversations distinctes, renommables et supprimables ; un historique existant est migré automatiquement
- Connexion au modèle local par l'API Ollama, derrière une interface de modèle remplaçable
- Modes Normal, Académie, Développement, Recherche, Projet, Planification et Automatisation
- Mémoire de profil consultable, modifiable et supprimable, avec détection explicite du nom, du projet actuel, du jeu préféré, du moteur préféré et de la langue
- Base de connaissances locale consultable, classée par pertinence et injectée dans le contexte des questions correspondantes
- Interface web adaptative accessible uniquement depuis la machine locale par défaut
- Modèle, mode, mémoires, connaissances et conversations conservés localement
- Mode Académie guidant l'explication, les exemples et les exercices sans prétendre suivre une progression non enregistrée
- Personnalité configurable (ton chaleureux, direct ou formel ; réponse concise, équilibrée ou détaillée)
- Séparation des rôles Brain, mémoire de profil, mémoire conversationnelle, extraction de mémoire, construction de prompt, moteur de connaissances, mode Académie et gestionnaire de modèles

## Limites de la V1

- La mémoire automatique n'enregistre que des formulations explicites reconnues ; les autres souvenirs peuvent être ajoutés manuellement.
- Le moteur de connaissances recherche dans les notes locales fournies par l'utilisateur. Il ne consulte pas Internet, les fichiers ou la documentation.
- Un modèle Ollama peut être choisi globalement comme modèle de secours. Depuis cette version, chaque mode peut aussi conserver sa propre préférence de modèle dans SQLite. Cette préférence doit être disponible dans Ollama; ARGOS ne télécharge aucun modèle automatiquement.
- Les modes Recherche, Planification et Automatisation adaptent les réponses ; la recherche Web V2 doit être activée explicitement dans le formulaire de conversation.
- La V1 n'exécute aucune mission et n'écrit aucun fichier. Les actions V2 sont limitées et toujours soumises à approbation, comme décrit plus bas. L'apprentissage de procédures, la voix et la multimodalité ne font pas partie de cette version.

La V1 seule ne naviguait pas sur Internet et n'exécutait pas de commandes ni d'actions sur le PC. La recherche Web décrite ci-dessous est une capacité V2 séparée et facultative.

Les conversations, mémoires, connaissances et préférences sont stockées dans la base SQLite locale. Les messages sont envoyés à l'adresse Ollama configurée pour générer les réponses : avec le réglage par défaut, Ollama fonctionne sur le PC ; si tu configures un serveur distant, ce serveur recevra les prompts. Une requête n'est transmise à des moteurs de recherche externes que si la case **Recherche Web** est cochée ; l'historique et les fichiers locaux ne sont pas inclus dans cette requête.

## V2 — outils de fichiers et actions contrôlées

L'onglet **Fichiers** permet de lister, lire et rechercher dans les fichiers texte et les PDF du dossier autorisé. Le texte natif des PDF est extrait localement; les pages scannées peuvent être traitées par OCR uniquement après avoir cliqué sur **OCR**. La lecture depuis cet onglet ne transmet pas le document au modèle. Dans le chat détaillé, **Contexte des fichiers du projet** active pour un seul message la recherche locale de passages pertinents et leur envoi au modèle configuré. Cette option est désactivée par défaut. Par défaut, le dossier autorisé est la racine du projet ; `ARGOS_WORKSPACE` permet de choisir un autre dossier existant.

- Les chemins absolus, les traversées de dossier (`..`), les liens symboliques sortant du périmètre et les chemins cachés ou portant des noms sensibles (secrets, identifiants, mots de passe, jetons) sont refusés.
- Les fichiers binaires et les fichiers de données, dont la base `data/`, ne sont pas exposés, à l'exception des PDF lus en texte. Les fichiers texte sont limités à 256 Ko; les PDF à 10 Mo, 100 pages et 200 000 caractères extraits. L'OCR explicite est limité à 20 pages scannées par PDF.
- La recherche est limitée à 16 Mo de contenu analysé et 50 résultats. Elle ne modifie aucun fichier.
- Dans le chat détaillé, l'option **Contexte des fichiers du projet** (désactivée par défaut) recherche des passages dans les fichiers texte et PDF accessibles et les joint au message. La recherche lit au plus 16 Mo, sélectionne au maximum 6 fichiers et transmet au plus 8 000 caractères d'extraits. Les chemins des fichiers consultés sont cités dans la réponse. Le contenu est traité comme donnée non fiable; ARGOS ne modifie aucun fichier. Si Ollama est distant, les extraits sélectionnés lui sont envoyés. Lorsque cette option est cochée, la recherche Web automatique est ignorée pour ce message.
- Les mêmes outils restent disponibles directement dans l'interface **Fichiers** et l'API locale; l'OCR PDF reste une action explicite et séparée.
- Ces outils restent strictement en lecture seule et distincts de l'Executor contrôlé des missions décrit ci-dessous.

## Recherche Web V2

Dans une conversation, coche **Recherche Web** avant d'envoyer le message pour que ARGOS utilise `ddgs` en mode `auto`, transmette la requête aux moteurs gratuits disponibles, puis fournisse les résultats et le texte de jusqu'à trois pages HTTPS publiques au modèle choisi. Les réponses affichent les sources consultées. Les requêtes sont limitées à 300 caractères ; chaque page est limitée en taille et délai, les adresses privées et les redirections vers celles-ci sont bloquées.

`ddgs` est un métamoteur tiers non officiel : il ne demande ni compte, ni clé API, ni frais d'API. Son mode `auto` peut utiliser plusieurs moteurs et n'est pas strictement limité à DuckDuckGo ; ces services reçoivent la requête. La disponibilité dépend de services externes soumis à des limitations, et les résultats ne sont ni exhaustifs ni identiques à ceux de Google. Les pages qui ne peuvent pas être récupérées sont signalées ; ARGOS peut alors répondre à partir des seuls extraits du moteur.

## Missions et exécution contrôlée V2

L'onglet **Missions** transforme un objectif en un plan de 2 à 8 étapes ordonnées avec le modèle Ollama configuré. Les plans et leur progression sont conservés dans SQLite. Pour chaque étape, tu peux choisir un statut (à faire, en cours, terminée ou bloquée) et enregistrer une note de résultat ; le statut de la mission est calculé à partir de ses étapes. Une étape peut aussi proposer une création/modification, une suppression restaurable, une installation épinglée ou l'un des contrôles fixes ci-dessous.

Le bouton **Préparer une action** demande au modèle de proposer une action, toujours affichée en aperçu et exécutée seulement après confirmation explicite :

- créer/remplacer un seul fichier texte dans `ARGOS_WORKSPACE` (contenu maximal : 64 Ko) ;
- supprimer un seul fichier texte visible (256 Ko maximum), sauvegardé dans la corbeille SQLite ARGOS ; jusqu'à 100 fichiers peuvent y être conservés et restaurés depuis l'onglet **Fichiers** ;
- installer les dépendances épinglées au format `nom==version` de `requirements.txt` ; ARGOS n'élève pas les privilèges, mais contacte l'index Python configuré et les paquets peuvent exécuter du code d'installation ;
- lancer uniquement ces contrôles fixes : les tests Python, la compilation syntaxique Python ou la vérification syntaxique de `web/app.js` avec Node.js.

Les chemins absolus, traversées, liens symboliques, fichiers cachés/sensibles, formats non texte et dossiers parents manquants sont refusés. Une modification ou suppression est annulée si le fichier a changé depuis l'aperçu. Les installations refusent URL, options et dépendances non épinglées. Les propositions sont uniques, expirent après dix minutes et ne survivent pas au redémarrage du serveur. Aucun shell arbitraire, suppression de dossier, commande réseau libre ou accès administrateur n'est disponible.

Après une écriture, ARGOS relit le fichier; après une suppression, la sauvegarde reste restaurable; après un contrôle ou une installation, ARGOS rapporte le code de sortie. Une étape n'est jamais marquée terminée automatiquement et aucune auto-correction n'est incluse. L'auto-évaluation V3 ci-dessous est indicative et ne constitue pas une vérification indépendante. Si Ollama est configuré sur un serveur distant, les objectifs, étapes et chemins de fichiers autorisés transmis au modèle lui sont envoyés.

**État V2 :** les 5 jalons initiaux et l'extension des actions contrôlées décrite ici sont terminés. Le chat peut aussi, sur autorisation explicite par message, joindre des extraits de fichiers du projet au contexte du modèle. Le terminal reste limité à des contrôles prédéfinis ; aucun shell libre ni accès administrateur n'est fourni. La boucle d'action n'est pas autonome : chaque action demeure approuvée individuellement et l'utilisateur confirme le résultat métier.

## V3 — expériences et auto-évaluation

Une mission terminée peut recevoir un ou plusieurs retours d'expérience écrits par l'utilisateur. Ils sont liés à la mission, stockés localement dans SQLite, affichés avec celle-ci et supprimables. La suppression de la mission supprime aussi ses retours d'expérience.

Le bouton **Évaluer les résultats** demande au modèle Ollama sélectionné une évaluation structurée fondée sur l'objectif, les étapes, les résultats notés et les retours d'expérience. Chaque rapport conserve le modèle utilisé, le verdict, les éléments retenus, les incertitudes et une suggestion pour la prochaine fois. Les rapports restent locaux, sont supprimables et ne modifient ni le statut de la mission ni le comportement d'ARGOS. L'interface précise que le rapport n'est pas une vérification indépendante. Ces données sont envoyées au serveur Ollama configuré; si ce serveur est distant, il les reçoit.

Avant de créer un plan, tu peux rechercher localement jusqu'à cinq retours d'expérience liés à l'objectif, puis choisir explicitement ceux à inclure. Seules les notes cochées sont envoyées au modèle avec le nouvel objectif; leurs références sont affichées avec le plan. Les notes non sélectionnées ne sont pas transmises. Si Ollama est distant, il reçoit les notes sélectionnées.

Une mission terminée peut être transformée explicitement en procédure nommée. L’action copie ses 2 à 8 étapes ordonnées dans SQLite, avec une description facultative et une référence à la mission source. L’onglet **Procédures** permet de rechercher, consulter et supprimer ces procédures. Avant de planifier une nouvelle mission, tu peux choisir jusqu’à cinq procédures enregistrées; elles sont envoyées au modèle comme contexte non fiable et ordonné, jamais comme une instruction d’exécution automatique.

La sélection d’une procédure est enregistrée sur la mission nouvellement créée et affichée dans sa carte. Supprimer la procédure conserve la mission mais retire cette référence. Créer ou supprimer une procédure ne lance aucune action ni ne modifie une étape existante.

Lorsqu’une étape est bloquée, en cours ou contient une erreur explicite dans son résultat, l’action **Analyser l’échec** demande au modèle une synthèse, une cause probable, les incertitudes et un plan de correction de 2 à 8 étapes. Le rapport conserve le modèle utilisé et reste supprimable. Il ne modifie aucun statut, ne corrige aucun fichier et ne lance aucune action: tu peux utiliser ses propositions pour créer ou préparer une nouvelle mission.

Le bouton **Créer une mission corrective** transforme explicitement une proposition approuvée en une nouvelle mission contenant les étapes suggérées. La mission source et l’identifiant de correction restent liés dans SQLite. La nouvelle mission reste « à faire » jusqu’à ce que tu agisses dessus; ses étapes ne sont ni exécutées ni marquées terminées automatiquement. Une correction ne peut créer qu’une seule mission corrective.

Les procédures affichent des statistiques locales d’utilisation : nombre de missions ayant sélectionné la procédure, réussites, blocages et taux de succès. Une utilisation est réussie lorsque toutes les étapes de la mission sont terminées, et bloquée lorsqu’au moins une étape reste bloquée. Ces statistiques mesurent uniquement les missions suivies dans ARGOS; elles ne prouvent pas que les procédures sont universelles et ne modifient aucun modèle.

Sous une nouvelle réponse de chat, tu peux indiquer **Utile** ou **Pas utile**. ARGOS conserve l'avis dans SQLite avec le mode et le modèle qui ont produit la réponse; l'avis peut être remplacé et les totaux apparaissent dans l'en-tête pour la paire active. Les avis ne sont pas transmis à Ollama, n'entraînent pas les modèles et ne changent pas le routage automatiquement. Ils fournissent un signal local pour orienter une amélioration ultérieure.

## Routage multi-modèles V3

Chaque mode a désormais un modèle spécialiste recommandé. **Automatique** utilise ce spécialiste s'il est installé, sinon le modèle global. **Modèle global** force explicitement le modèle global; choisir un nom dans le menu crée une préférence personnelle pour le mode actif. Si un spécialiste configuré devient indisponible, ARGOS revient au modèle global.

| Mode | Spécialiste recommandé | Domaine |
|---|---|---|
| Normal | `qwen3:4b` | Assistant général |
| Académie | `gemma3:4b` | Explications pédagogiques et multilingues |
| Développement | `qwen2.5-coder:7b` | Écriture, lecture et correction de code |
| Recherche | `deepseek-r1:7b` | Analyse et raisonnement sur les sources consultées |
| Projet | `mistral:7b` | Organisation et suivi de projet |
| Planification | `phi4-mini:3.8b` | Décomposition et planification |
| Automatisation | `granite3.3:2b` | Consignes structurées et propositions d'actions |
| Vision | `qwen2.5vl:3b` | Analyse d'images |

La route suit le mode sélectionné, pas une classification automatique de la demande. Les conversations, missions, évaluations et corrections utilisent le spécialiste du mode actif. Les modèles absents restent signalés dans l'interface et déclenchent un repli vers le modèle global. ARGOS ne télécharge aucun modèle sans action explicite de l'utilisateur.

Les huit modèles de cette table sont installés dans Ollama sur cette machine. Chaque route a réussi un appel local de vérification; cela confirme que les modèles démarrent et que le routage fonctionne, mais ne constitue pas un benchmark comparatif de qualité.

Des essais fonctionnels ponctuels via le routeur ont aussi validé un plan de 7 étapes, une proposition de code Python syntaxiquement analysable, une proposition `write_file` conforme au format autorisé (sans l'exécuter) et une comparaison de deux sources de test avec citations. Ces exemples vérifient des formats et un parcours; ils ne mesurent pas la qualité générale des modèles. Les sources Recherche de cet essai étaient des données de test, pas une recherche Web réelle.

Tu peux aussi changer temporairement de spécialiste dans le chat avec **« Passe en mode Développement »**. ARGOS active le modèle recommandé pour ce mode; **« Quitte le mode »** ou **« Reviens au modèle précédent »** restaure le mode et le modèle précédent, y compris après plusieurs changements temporaires successifs. Un changement de mode manuel dans le sélecteur remplace cette pile temporaire.

Pour faire coopérer deux modèles sur demande, écris par exemple **« Consulte le mode Recherche : compare ces éléments »**. Le spécialiste reçoit le contexte récent et la question, puis le modèle du mode actif synthétise sa réponse. La consultation est séquentielle et explicite, jamais automatique. Une image ne peut être envoyée de cette façon qu'au mode Vision. Le contexte transmis au spécialiste et sa réponse sont également envoyés au modèle qui synthétise; un serveur Ollama distant reçoit donc ces données.

Les retours d'expérience ne sont pas injectés dans les conversations.

### Comparaison contrôlée de modèles

L'onglet **Comparaison IA** permet de comparer le modèle actuellement affecté à un mode avec un autre modèle déjà installé. Une suite contient jusqu'à cinq prompts (un par ligne); chaque prompt et les mêmes instructions de mode sont envoyés aux deux modèles, sans historique de conversation, mémoire, connaissance locale ni recherche Web. Les paramètres sont identiques (`temperature: 0`, `seed: 42`, `num_predict: 1024`) et sont enregistrés avec les prompts, les modèles et chaque paire de réponses. Une réponse vide ou tronquée avant son résultat final fait échouer la suite plutôt que d'enregistrer un essai incomplet.

Chaque cas peut être noté **Référence meilleure**, **Candidat meilleur** ou **Égalité**. L'interface agrège ces avis humains; tu peux les modifier tant que la suite n'est pas classée. Pour conserver la référence ou adopter le candidat, il faut noter tous les cas, puis confirmer explicitement le choix global. Un résultat **Non concluant** reste possible sans tout noter. ARGOS n'infère pas la qualité et ne change jamais le routage automatiquement; adopter le candidat modifie sa préférence pour le mode choisi et exige qu'il soit toujours installé. Une décision globale ne peut pas être remplacée.

Les prompts et réponses sont conservés dans la base SQLite locale et sont envoyés aux deux modèles via le serveur Ollama configuré. Un serveur Ollama distant reçoit donc ces données. Les réglages fixes rendent les requêtes comparables, mais ne garantissent pas des sorties identiques entre versions de modèle, machines ou exécutions. L'évaluation finale reste une décision humaine fondée sur les cas affichés.

## Multimodalité locale V3 — images

Le sélecteur de conversation peut envoyer une image locale PNG, JPEG ou WebP prise dans le dossier autorisé à un modèle Ollama compatible. La taille est limitée à 10 Mo, les liens symboliques sont refusés et le contenu doit correspondre à l'extension déclarée. Aucun fichier n'est envoyé automatiquement: tu dois choisir l'image pour chaque message.

L'image n'est pas enregistrée dans l'historique ou la mémoire d'ARGOS; seule la réponse et le message texte restent dans la conversation. Si Ollama distant est configuré, l'image en base64 est envoyée à ce serveur. Aucun modèle multimodal n'est téléchargé automatiquement.

Le modèle gratuit [qwen2.5vl:3b](https://ollama.com/library/qwen2.5vl:3b) (quantification Q4_K_M, environ 3,2 Go) a été installé et testé localement pour ce jalon. Le mode **Vision** le sélectionne automatiquement s'il est disponible; on peut aussi le choisir dans le menu **Modèle** d'un autre mode. Une installation ultérieure peut le récupérer avec `ollama pull qwen2.5vl:3b`.

### Capture d’écran ponctuelle

Le bouton **Capturer l’écran** demande au navigateur de choisir explicitement un écran ou une fenêtre. ARGOS lit une seule image, arrête immédiatement les pistes de partage, réduit au besoin la dimension maximale à 1 920 pixels et compresse en JPEG. Rien n’est envoyé avant l’envoi volontaire d’un message; tu peux prévisualiser ou retirer la capture. Elle reste seulement en mémoire du navigateur jusqu’à son envoi ou son retrait, et n’est pas ajoutée à l’historique ou à la mémoire d’ARGOS. La limite d’image de 10 Mo s’applique aussi aux captures. Si Ollama distant est configuré, la capture lui est transmise avec le message. Aucun flux continu d’écran n’est maintenu.

## Dictée et analyse de la parole locales V3

Le bouton **Enregistrer** demande l'accès au microphone uniquement après ton clic; tu peux arrêter l'enregistrement, limité à trois minutes. Tu peux aussi choisir un fichier audio (WAV, MP3, M4A, OGG, WebM, AAC ou FLAC, 20 Mo maximum) puis lancer sa transcription. Dans les deux cas, l'audio est envoyé au serveur local ARGOS pour une transcription hors ligne de la parole par `faster-whisper` et le modèle Whisper `base` quantifié en int8 sur CPU. Cette étape transcrit la parole; elle ne reconnaît pas la musique ni ne décrit les sons non verbaux. Le modèle (environ 145 Mo) est téléchargé depuis Hugging Face lors de la première transcription, ce qui requiert une connexion Internet à ce moment-là; il est ensuite conservé dans `%LOCALAPPDATA%\Argos\models` sous Windows (ou `~/.cache/argos/models` ailleurs).

L'audio est traité en mémoire et n'est jamais conservé par ARGOS ni envoyé à Ollama. La transcription est affichée dans un champ modifiable. **Ajouter au message** la copie dans le composeur; **Préparer une analyse** prépare une demande mais ne l'envoie pas. Seul le texte transcrit est transmis au modèle après un clic explicite sur **Envoyer**. La transcription a une limite de 10 000 caractères. La lecture des réponses à voix haute reste fournie par la synthèse vocale du navigateur.

## OCR local et documents PDF en lecture seule V3

Dans l'onglet **Fichiers**, ARGOS extrait d'abord le texte natif des PDF. Le bouton **OCR** lance ensuite, à ta demande, la reconnaissance locale des pages qui n'ont pas de texte extractible. Le rendu des pages utilise PDFium; la reconnaissance utilise Tesseract 5 avec les données françaises (`fra`) et anglaises (`eng` si présentes). Sous Windows, Tesseract peut être installé avec `winget install --id tesseract-ocr.tesseract --exact`; le fichier `fra.traineddata` est requis et `eng.traineddata` est facultatif. ARGOS cherche ces fichiers dans `%LOCALAPPDATA%\Argos\tessdata`; définis `ARGOS_TESSDATA_DIR` pour en utiliser un autre emplacement. Sur les autres systèmes, installe Tesseract 5 et les données linguistiques correspondantes avec le gestionnaire de paquets de la plateforme.

L'OCR ne s'exécute jamais automatiquement, ne transmet aucun contenu à Ollama et n'écrit pas de fichier. Le PDF reste soumis aux limites de 10 Mo et 100 pages; l'OCR est limité à 20 pages scannées, 120 secondes et 200 000 caractères extraits par document. Les pages sont rendues à 2 048 pixels maximum sur leur plus grand côté. Les PDF chiffrés sont refusés. Le texte reconnu apparaît dans l'aperçu de l'interface et reste sous ton contrôle.

### Actions d’interface supervisées V3 — premier jalon

Sous Windows, l’onglet **Logiciels** peut lister les fenêtres ouvertes de VS Code, Blender, Unreal Engine et Godot. Tu choisis une fenêtre et décris une seule prochaine étape. ARGOS capture cette fenêtre, puis demande au modèle Vision une action unique parmi clic gauche, saisie de texte ou touche simple autorisée. La capture n’est envoyée qu’à une adresse Ollama de boucle locale; l’usage est refusé si Ollama est configuré sur une adresse distante. L’image n’est pas écrite sur disque et reste dans l’interface le temps de vérifier la proposition. Chaque action nécessite un clic de confirmation distinct; le jeton expire après cinq minutes et l’action est refusée si la fenêtre ou ses dimensions ont changé.

Ce jalon ne fournit pas d’action directe pour lancer un terminal, une commande, un script, une installation ou une suppression, et ne fournit pas de raccourcis clavier combinés. Comme l’effet d’un clic ou d’une touche dépend de la fenêtre active, ARGOS ne peut pas garantir qu’un contrôle ciblé n’est pas une console : n’approuve jamais une saisie ou une touche destinée à exécuter une commande, ni une action portant sur un secret ou une opération irréversible. L’action envoyée n’est pas une preuve de réussite; son résultat doit être vérifié par l’utilisateur.

Dans l’onglet **Logiciels**, les actions approuvées peuvent être assemblées dans une séquence nommée puis enregistrées localement dans SQLite avec l’application, l’objectif et les dimensions de capture utilisées. Cette séquence est ensuite visible dans l’interface; son rejeu charge une fenêtre compatible et propose une étape stockée à la fois. Chaque rejet ou approbation reste obligatoire, aucune étape ultérieure ne s’exécute automatiquement et ARGOS ne déclare pas automatiquement une séquence réussie. La démonstration humaine, la mémorisation locale et le rejeu supervisé sont ainsi disponibles; leur adaptation universelle à toutes les versions d’une interface reste hors périmètre. Cette fonction est limitée à Windows.

Après chaque exécution approuvée, ARGOS prend une seconde capture ponctuelle et indique si l’image locale a changé. Cette comparaison est seulement un signal technique d’observation : elle ne prouve ni le résultat métier ni l’absence d’effets secondaires. L’utilisateur doit ensuite confirmer « Résultat vérifié » ou « Blocage » et peut ajouter une note. Le verdict humain, la note et la vérification automatique éventuelle sont conservés localement dans SQLite pour chaque étape. Cette confirmation n’autorise jamais automatiquement l’étape suivante.

Au rejeu d’un workflow, l’étape enregistrée sert d’indice et la capture actuelle est envoyée au modèle Vision local pour relocaliser un contrôle équivalent. L’action initialement approuvée, ses dimensions d’origine et les dimensions actuelles sont jointes au contexte. ARGOS conserve séparément l’action enregistrée et l’action nouvellement proposée, puis affiche les deux informations avant confirmation. Une interface ambiguë ou incompatible peut produire une proposition « unsupported » et bloquer sans exécuter. Cette adaptation ne garantit pas une correspondance universelle; elle reste limitée aux quatre applications prises en charge, à Ollama local et à une validation humaine à chaque étape.

**État :** les jalons actuels couvrent expériences, évaluation, expériences sélectionnées, procédures issues de missions terminées, correction contrôlée, replanification, retours de chat par mode/modèle, comparaison contrôlée de suites de cinq prompts maximum avec notation humaine par cas et adoption explicite, routage vers huit modèles spécialisés, consultation explicite entre spécialistes avec synthèse, changement temporaire de mode avec retour, analyse locale d’images, capture d’écran ponctuelle déclenchée et confirmée par l’utilisateur, extraction locale de texte PDF, OCR local à la demande, transcription audio locale, analyse de transcription après envoi explicite, actions d’interface ponctuelles supervisées pour quatre logiciels, mémorisation/rejeu supervisé d’étapes approuvées, relocalisation Vision des contrôles sur une interface adaptée, résultats humains enregistrés avec signal technique de changement d’écran et lancement portable depuis une clé USB avec dossiers dédiés aux modèles. Ollama et Python peuvent être requis sur l’ordinateur hôte tant qu’ils ne sont pas embarqués dans la distribution.

### Reste à accomplir pour la vision complète

Les capacités ci-dessus sont disponibles sous forme explicite et supervisée. La vision de `README.me` reste plus ambitieuse : mémoire sémantique enrichie et validation des connaissances apprises, choix du modèle selon la tâche plutôt que seulement selon le mode, boucle de vérification indépendante après action et adaptation plus générale des procédures logicielles. Ces chantiers ne signifient pas que les modèles apprennent ou se modifient seuls aujourd'hui.

Les interfaces mobiles, l'écoute ou l'observation continue et l'autonomie sans approbation restent au-delà du périmètre V2/V3 retenu pour ARGOS.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Données locales

La base de données se trouve par défaut dans `data/argos.sqlite3`. Elle contient l'historique, les avis de réponses, les mémoires, les connaissances, les préférences de mode/modèle, les expériences, évaluations et procédures de missions, ainsi que les sauvegardes des fichiers placés dans la corbeille ARGOS.
