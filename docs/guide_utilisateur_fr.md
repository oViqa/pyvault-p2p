# Guide d'utilisation de PyVaultP2P

PyVault envoie **un fichier** à **une personne**, chiffré de bout en bout. C'est un prototype
académique : ne l'utilisez pas pour des données sensibles.

État au 1er janvier 2027 : le transfert fonctionne sur un seul ordinateur et, par le relais, entre deux
réseaux ([résultats](test_results.md#two-network-test)).

## 1. Installation

Il faut Python 3.11 ou plus et [uv](https://docs.astral.sh/uv/getting-started/installation/). Les
commandes sont les mêmes dans PowerShell (Windows) et dans un terminal Linux :

```
git clone ADRESSE-DU-DEPOT pyvault-p2p
cd pyvault-p2p
uv sync --locked
uv run pyvault --version
```

Remplacez `ADRESSE-DU-DEPOT` par l'adresse du dépôt Git. La dernière commande affiche
`pyvault 0.1.0`. Avec une archive zip, décompressez-la à la place de
`git clone`.

| Système | Ce qui a été testé |
|---|---|
| Linux (WSL2, Ubuntu 24.04) | Installation avec `uv sync --locked`, puis les commandes des sections 2 à 4, en direct et par le relais ([résultats](test_results.md)) |
| Windows 11 | Installation depuis le zip avec `uv`, suite de tests et transferts avec WSL2, sur le même PC. L'installation sur un autre PC est **non vérifiée**. |

Toutes les commandes suivantes se lancent dans le dossier `pyvault-p2p`.

## 2. Envoyer un fichier sur un seul ordinateur

Ouvrez trois terminaux.

**Terminal 1, le service.** Laissez-le ouvert :

```
uv run pyvault serve
```

**Terminal 2, l'émetteur :**

```
uv run pyvault send monfichier.pdf
```

Il affiche un code de salon, par exemple `Room code: 739-412`. Ce code est valable 120 secondes et
ne sert qu'une fois.

**Terminal 3, le récepteur.** Remplacez `XXX-XXX` par le code affiché :

```
uv run pyvault receive XXX-XXX
```

Le fichier arrive dans le dossier `received`. Pour en choisir un autre, ajoutez `--out DOSSIER`.

## 3. Comparer le code de sécurité

Seul le terminal **du récepteur** affiche un second code, avec une espace au milieu :

```
Safety code:  NNN NNN
Did they say that it matches? [y/N]
```

1. Le récepteur lit les **six chiffres** à voix haute, en personne ou au téléphone. N'utilisez pas une
   messagerie : un attaquant pourrait modifier le message.
2. L'expéditeur **tape** ce qu'il entend. Son écran n'affiche jamais le code : personne ne peut donc
   approuver sans écouter. Il y a trois essais, pour les fautes de frappe.
3. Le code est accepté : l'expéditeur le dit, puis le récepteur tape `y`, puis Entrée.
4. Le code est refusé alors qu'il a été bien lu et bien tapé : arrêtez des deux côtés. Rien n'est envoyé.

Vous avez 90 secondes. La touche Entrée seule veut dire « non ».

| Code | Exemple | Rôle |
|---|---|---|
| Code de salon | `739-412` (tiret) | Trouver l'autre personne |
| Code de sécurité | `NNN NNN` (espace) | Vérifier que personne n'intercepte l'échange |

## 4. Résultat

- L'émetteur affiche `SENT`, puis `The receiver verified and saved the file.`
- Le récepteur affiche `RECEIVED`, avec le chemin du fichier.
- Les deux affichent la même empreinte `sha256`.

Un fichier existant n'est **jamais écrasé** : le nouveau s'appelle `monfichier (1).pdf`. Un fichier
incomplet ou modifié n'est pas enregistré ([file_manager.py](../src/pyvault/file_manager.py)).

Si vous faites Ctrl+C ou fermez le terminal sous Linux, le fichier temporaire est supprimé. Après une
coupure de courant, ou si vous fermez la fenêtre sous Windows, un fichier `.pyvault-….part` peut
rester dans le dossier d'arrivée. Il est incomplet : supprimez-le.

Pour arrêter le service, faites Ctrl+C dans le terminal 1. Le message `cancelled` est normal.

### Garder un historique (facultatif)

Par défaut, PyVault n'enregistre rien sur vos transferts. Pour garder une trace, ajoutez `--history` :

```
uv run pyvault send monfichier.pdf --history
uv run pyvault history list
uv run pyvault history clear
```

L'historique reste sur votre ordinateur. Il contient l'heure (UTC), le sens, le résultat, la taille,
le type de chemin et la durée. Il ne contient **pas** le nom du fichier, les codes ni les adresses.
`clear` demande une confirmation et ne supprime pas vos fichiers. Le fichier `history.db` se trouve
dans `~/.local/share/pyvault` (Linux) ou `%LOCALAPPDATA%\pyvault` (Windows).

## 5. Options utiles

| Option | Commandes | Effet |
|---|---|---|
| `--server URL` | `send`, `receive` | Adresse du service. Par défaut : variable `PYVAULT_SERVER`, sinon `ws://127.0.0.1:8765`. |
| `--transport auto\|direct\|relay` | `send`, `receive` | Chemin réseau. `auto` essaie le direct, puis le relais. |
| `--out DOSSIER` | `receive` | Dossier d'arrivée |
| `--access-prompt` | `send`, `receive` | Demande le secret d'accès, sans l'afficher |
| `--history` | `send`, `receive` | Ajoute ce transfert à l'historique local |
| `--bind IP`, `--advertise IP` | `send` | Interface d'écoute et adresse annoncée pour le direct |
| `--allow-direct-net RÉSEAU` | `receive` | Réseau autorisé pour le direct. Par défaut : cet ordinateur seulement. |
| `--port PORT` | `serve` | Port du service, par exemple si 8765 est occupé |

Aide complète : `uv run pyvault send --help`, et de même pour les autres commandes.

## 6. Entre deux réseaux

La procédure est dans [demo.md](demo.md). Elle utilise un tunnel Cloudflare temporaire et gratuit,
un secret d'accès, et des fichiers de 50 Mo au plus. Elle a été
exécutée le 1er janvier 2027 avec des fichiers de 5 Mio, dans les deux sens.

### Avec le site web

`scripts/web_demo.sh` démarre MongoDB et le site sur <http://localhost:8765/>. Ouvrez-le dans deux
fenêtres Chrome : « Send a file » dans l'une, « Receive » dans l'autre. Comparez le code de sécurité, puis
approuvez des deux côtés. Limite : 50 Mio. Installation et détails : [web_guide.md](web_guide.md).

## 7. Codes de sortie

Pour lire le code : `echo $?` sous Linux, `$LASTEXITCODE` dans PowerShell. Source :
[exceptions.py](../src/pyvault/exceptions.py).

| Code | Signification | Que faire |
|---|---|---|
| 0 | Succès | Rien |
| 2 | Mauvaise utilisation : option, code mal formé, port occupé, pas de vrai terminal | Corriger la commande |
| 3 | Code de sécurité refusé ou sans réponse à temps, ou `history clear` annulé | Recommencer. Si les codes diffèrent encore, ne pas envoyer. |
| 4 | Service injoignable, salon refusé ou connexion perdue | Vérifier le service et l'adresse, puis recommencer |
| 5 | Erreur de protocole ou d'authentification, ou arrêt par l'autre côté | Demander à l'autre personne, puis recommencer |
| 6 | Fichier endommagé, donc non enregistré | Recommencer |
| 7 | Problème de fichier ou de disque | Vérifier le nom, les droits et l'espace libre |
| 8 | Fichier envoyé, mais non confirmé | Demander au récepteur s'il a le fichier |
| 130 | Arrêt par Ctrl+C | Rien. Sous Windows, Ctrl+C à la question du code donne 3. |

## 8. Erreurs fréquentes

| Message | Cause | Solution |
|---|---|---|
| `cannot reach rendezvous service` | Le service est arrêté, ou l'adresse est fausse | Lancer `uv run pyvault serve` |
| `server URL must start with ws:// or wss://` | Adresse en `http://` ou `https://` | Remplacer `https://` par `wss://` |
| `rendezvous refused: room_unavailable` | Code faux, déjà utilisé ou expiré | Relancer `send` et prendre le nouveau code |
| `rendezvous refused: expired` | Personne n'a rejoint le salon en 120 s | Relancer `send` |
| `rendezvous refused: access_denied` | Secret d'accès faux ou absent | Ajouter `--access-prompt` et ressaisir le secret |
| `rendezvous refused: rate_limited` | Trop d'essais en une minute | Attendre une minute |
| `cannot listen on ... address already in use` | Le port est déjà pris | Arrêter l'autre service, ou `serve --port 8766` avec `--server ws://127.0.0.1:8766` des deux côtés |
| `run this in an interactive terminal` | La réponse est envoyée par un tube ou un script | Utiliser un vrai terminal |
| `file name contains too many spaces in a row` | Trois espaces ou plus à la suite, qui pourraient cacher la vraie extension | Renommer le fichier |
| `room code must be six digits` | Code incomplet | Recopier les six chiffres |
| `cannot open the file` | Chemin faux ou droits insuffisants | Vérifier le chemin. Mettre des guillemets s'il contient des espaces. |
| `no permitted direct candidate was reachable` | Le direct est impossible | Utiliser `--transport auto` ou `relay` des deux côtés |
