# Guide de soutenance : PyVaultP2P

État au 1er janvier 2027. Les phrases sont courtes pour être dites à voix haute.

> **À dire clairement au jury :** c'est un prototype académique. Le transfert a été testé sur un seul
> ordinateur, puis entre deux ordinateurs sur deux réseaux, par le relais, avec des fichiers de 5 Mio.
> Le site web a été testé dans Chrome, sur un seul ordinateur.
> La connexion directe entre deux ordinateurs est **non vérifiée**. Le projet n'a pas eu d'audit
> professionnel.

## 1. Plan de la présentation

Durée supposée : 15 minutes, puis les questions. Adaptez-la à la durée fixée par le jury.

| Temps | Partie | Message principal |
|---|---|---|
| 0:00 – 1:30 | Problème | « Envoyer un fichier par un réseau en qui je n'ai pas confiance. » |
| 1:30 – 3:00 | Architecture | Un rendez-vous, une connexion directe, sinon un relais qui ne stocke rien |
| 3:00 – 6:30 | Protocole | Échange de clés, engagement, code à six chiffres, chiffrement |
| 6:30 – 10:30 | Démonstration locale | Site web, puis en ligne de commande : transfert, relais, refus, attaques bloquées. Coupez C ou D si le temps manque. |
| 10:30 – 12:30 | Résultats | Tests, mémoire mesurée |
| 12:30 – 14:00 | Limites | Connexion directe entre deux ordinateurs non vérifiée, pas de preuve, revues par une IA |
| 14:00 – 15:00 | Conclusion | Ce que j'ai appris, ce qui reste à faire |

## 2. Expliquer le protocole simplement

**Étape 1 : se trouver.** L'émetteur demande un salon au service. Il reçoit un code, par exemple
`739-412`. Le récepteur entre ce code. Le code sert une seule fois
([signaling_server.py](../src/pyvault/signaling_server.py)).

**Étape 2 : choisir un chemin.** Le récepteur essaie une connexion TCP directe pendant 5 secondes.
Si elle échoue, les deux passent par le relais ([transport.py](../src/pyvault/transport.py)).

**Étape 3 : créer un secret commun.** Chaque côté crée une paire de clés X25519. Ils échangent les
clés publiques et calculent le même secret, sans jamais l'envoyer
([crypto_engine.py](../src/pyvault/crypto_engine.py)).

**Étape 4 : détecter un intrus.** Un attaquant au milieu pourrait remplacer les clés publiques. Les
deux écrans affichent donc un code court, le **SAS** (*Short Authentication String*). S'il y a un
attaquant, les codes ne correspondent pas, sauf coïncidence. Les deux personnes comparent
([handshake.py](../src/pyvault/handshake.py)).

**Étape 5 : envoyer.** Après deux « oui », le fichier part en blocs de 64 Kio, chiffrés avec
AES-256-GCM. Le récepteur vérifie le SHA-256, puis donne au fichier son nom final
([peer_transfer.py](../src/pyvault/peer_transfer.py)).

**L'image de l'enveloppe.** Le récepteur met son nombre aléatoire dans une enveloppe fermée. C'est
l'engagement. L'émetteur montre ensuite son nombre. Alors seulement, le récepteur ouvre
l'enveloppe. Personne ne peut choisir son nombre après avoir vu celui de l'autre.

## 3. Diagramme de séquence

Il suit [signaling_server.py](../src/pyvault/signaling_server.py),
[transport.py](../src/pyvault/transport.py), [handshake.py](../src/pyvault/handshake.py) et
[peer_transfer.py](../src/pyvault/peer_transfer.py). L'ordre des trames est vérifié par
`test_success_in_memory_and_frame_order` ([test_handshake.py](../tests/test_handshake.py)) et
`test_record_order_matches_the_spec_example` ([test_transfer.py](../tests/test_transfer.py)).

```mermaid
sequenceDiagram
  participant S as Émetteur
  participant V as Service (signal + relais)
  participant R as Récepteur
  S->>S: ouvre le fichier et le port d'écoute
  S->>V: register (capacités, adresses candidates)
  V-->>S: registered (code de salon)
  Note over S,R: le code de salon est transmis au récepteur
  R->>V: join (code de salon)
  V-->>R: paired (adresses, jeton de relais)
  V-->>S: paired (jeton de relais)
  alt connexion directe possible en 5 s
    R->>S: connexion TCP
    R->>V: path = direct
    V-->>S: path = direct
  else sinon, relais
    R->>V: path = relay
    V-->>S: path = relay
    S->>V: relay_auth (jeton à usage unique)
    R->>V: relay_auth (jeton à usage unique)
    V-->>S: relay_ready
    V-->>R: relay_ready
  end
  Note over S,R: mêmes trames ensuite, en direct ou à travers le relais
  S->>R: HANDSHAKE KEY (pk_S)
  R->>S: HANDSHAKE KEY (pk_R)
  R->>S: HANDSHAKE_COMMIT (engagement C_R sur N_R)
  S->>R: HANDSHAKE NONCE (N_S)
  R->>S: HANDSHAKE NONCE (N_R)
  S->>S: vérifie C_R
  Note over S,R: les deux personnes comparent le SAS et répondent y
  S->>R: SAS_CONFIRM (chiffré, seq 0)
  R->>S: SAS_CONFIRM (chiffré, seq 0)
  S->>R: METADATA (nom, taille, nombre de blocs)
  loop chaque bloc de 64 Kio au plus
    S->>R: DATA_CHUNK (chiffré, seq + 1)
  end
  S->>R: TRANSFER_DONE (SHA-256, taille, nombre de blocs)
  R->>R: vérifie, puis publie le fichier
  R->>S: TRANSFER_RESULT (OK)
```

Les deux `SAS_CONFIRM` peuvent partir dans n'importe quel ordre. Les deux sont obligatoires avant
`METADATA`.

## 4. Démonstration locale

Ces commandes ont été exécutées le 23 décembre 2026 sous Linux (WSL2) :
[test_results.md](test_results.md). Sous Windows, cette séquence exacte est **non vérifiée**.

### Préparation, avant la soutenance

Dans le dossier `pyvault-p2p` :

```
uv sync --locked
mkdir ../demo-jury
uv run python -c "import os; open('../demo-jury/demo.bin','wb').write(os.urandom(5*2**20))"
```

Ouvrez trois terminaux dans ce dossier, avec une grande police. N'utilisez aucun fichier personnel.

### A. Transfert direct (1 min 30)

```
Terminal 1 :  uv run pyvault serve
Terminal 2 :  uv run pyvault send ../demo-jury/demo.bin
Terminal 3 :  uv run pyvault receive XXX-XXX --out ../demo-jury/recu
```

Remplacez `XXX-XXX` par le code du terminal 2. Lisez les deux codes de sécurité à voix haute. Tapez
`y` et Entrée des deux côtés. Montrez `path=direct`, `SENT`, `RECEIVED` et le même `sha256`.

*À dire :* « Le nom du fichier n'est envoyé qu'après les deux approbations. »

### B. Le code de salon ne sert qu'une fois (20 s)

Relancez la même commande dans le terminal 3, avec le même code. Résultat :
`rendezvous refused: room_unavailable`, code de sortie 4.

### C. Par le relais (50 s)

```
Terminal 2 :  uv run pyvault send ../demo-jury/demo.bin --transport relay
Terminal 3 :  uv run pyvault receive XXX-XXX --out ../demo-jury/recu --transport relay
```

Montrez `path=relay`, puis le fichier `demo (1).bin` : le premier n'est pas écrasé.

### D. Refuser le code (40 s)

Relancez les commandes de la partie A avec le nouveau code. Tapez `n` dans le terminal 3 (récepteur). Les deux
côtés s'arrêtent avec le code de sortie 3, et aucun fichier n'est ajouté.

### E. Les attaques, avec des tests (40 s)

```
uv run pytest -q tests/test_handshake.py::test_full_mitm_gives_different_safety_codes tests/test_transfer.py::test_tampered_chunk_saves_nothing tests/test_crypto.py::test_replay_and_gap_rejected
```

Résultat attendu : `3 passed`. Dans l'ordre : homme du milieu, bloc modifié, trame rejouée ou
manquante.

Pour finir, Ctrl+C dans le terminal 1. Le message `cancelled` est normal.

### F. Le site web (1 min 30), à montrer en premier

Avant la soutenance, lancez `scripts/web_demo.sh` et ouvrez <http://localhost:8765/> dans deux fenêtres
Chrome côte à côte. Le site utilise le port 8765 : pour les parties A à E, arrêtez-le d'abord avec Ctrl+C.

1. Fenêtre 1 : glissez `demo.bin`, puis créez le salon. Fenêtre 2 : « Receive », puis tapez le code.
2. Lisez les deux codes de sécurité à voix haute et approuvez des deux côtés.
3. Montrez le fichier vérifié, puis les statistiques sur la page d'accueil.

*À dire :* « Le navigateur chiffre lui-même. Le service ne voit que des trames chiffrées. »

### Si quelque chose échoue

| Problème | Solution |
|---|---|
| Pas de réseau dans la salle | La démonstration reste sur `127.0.0.1` et n'utilise pas Internet. Si `uv` cherche le réseau, ajoutez `--offline` : `uv run --offline pyvault serve`. |
| Le tunnel ou le second ordinateur ne marche pas | Passez à la démonstration locale. Montrez les résultats du 1er janvier ([test_results.md](test_results.md#two-network-test)). Ne présentez pas le test local comme un test à deux réseaux. |
| `address already in use` | `uv run pyvault serve --port 8766`, puis `--server ws://127.0.0.1:8766` avec `send` et `receive` |
| Le code de salon a expiré (300 s) | Relancez `send` |
| Rien ne démarre | Montrez [test_results.md](test_results.md) et le diagramme. Préparez aussi une capture vidéo de la démonstration : elle n'existe pas encore. |

## 5. Questions probables du jury

**1. Pourquoi X25519 ?**
C'est un échange de clés Diffie-Hellman sur courbe elliptique, normalisé par la RFC 7748. Les clés
publiques font 32 octets, donc la trame a une taille fixe. La bibliothèque `cryptography` le
fournit : je n'écris pas d'algorithme moi-même. Une clé publique qui donne un secret nul est refusée
(`test_low_order_public_key_rejected`, [test_crypto.py](../tests/test_crypto.py)).

**2. X25519 suffit-il contre un homme du milieu ?**
Non. X25519 protège contre une écoute passive. Il ne dit pas à qui appartient la clé publique.
L'authentification vient de la comparaison du SAS.

**3. Pourquoi s'engager avant de révéler ?**
Le SAS n'a que six chiffres. Sans engagement, un attaquant pourrait essayer beaucoup de valeurs
jusqu'à obtenir le même code des deux côtés. Avec l'engagement, le récepteur fixe `N_R` avant de voir
`N_S`. L'émetteur vérifie l'engagement avant de calculer le SAS
(`test_receiver_reveals_nonce_only_after_sender_nonce`, `test_tampered_receiver_frame_fails_commitment`,
[test_handshake.py](../tests/test_handshake.py)).

**4. Pourquoi six chiffres, et quelles sont les limites ?**
C'est un compromis : une personne peut les lire et les comparer. Il y a un million de valeurs, donc
une coïncidence reste possible. L'attaquant ne peut pas faire de recherche hors ligne, grâce à
l'engagement. La structure vient du *Numeric Comparison* de Bluetooth, que Lindell a analysé. Mais
j'ai changé des éléments. **Je n'annonce donc aucune probabilité d'attaque prouvée pour mon
protocole** ([ADR-003](decisions/ADR-003-sas-authentication.md)). Autre limite : si les personnes
tapent `y` sans comparer, la protection disparaît.

**5. Le SAS est-il secret ?**
Non. Il est calculé avec les clés publiques et les deux nombres aléatoires, qui passent en clair
pendant la poignée de main (`compute_sas`, [crypto_engine.py](../src/pyvault/crypto_engine.py)). Le
relais peut donc le calculer (`test_what_the_relay_can_and_cannot_see`,
[test_security.py](../tests/test_security.py)). Ce n'est pas grave : le SAS ne sert jamais de clé. Il doit être
**authentique**, pas secret. C'est pourquoi on le compare en personne ou au téléphone.

**6. Que voient le rendez-vous et le relais ?**
Le rendez-vous voit les codes de salon, les adresses IP, les adresses candidates et les jetons. Le
relais voit les clés publiques, l'engagement, les nombres aléatoires, le type et la taille des
trames, les horaires et le volume. Il peut donc estimer la taille du fichier. Aucun des deux ne voit
les clés privées, les clés dérivées, le nom ou le contenu du fichier
([relay.py](../src/pyvault/relay.py), [threat_model.md](threat_model.md)).

**7. Est-ce du « zero knowledge » ?**
Non. Une preuve à divulgation nulle de connaissance est une notion formelle précise. Je dis
« minimisation des données, sans stockage sur le serveur » ([protocol.md](protocol.md), §1).

**8. Comment garantir l'unicité des nonces avec AES-GCM ?**
Réutiliser un nonce avec la même clé casserait la sécurité de GCM. Le nonce fait 12 octets : 4 pour
le sens, 8 pour un compteur. Chaque sens a sa propre clé. Le compteur avance avant le chiffrement. Si
un envoi échoue, la clé est abandonnée, donc rien n'est rechiffré avec le même nonce
(`test_failed_send_discards_keys`, [test_handshake.py](../tests/test_handshake.py) ;
`test_record_layout_matches_spec`, [test_crypto.py](../tests/test_crypto.py)).

**9. Et si un attaquant rejoue ou réordonne des trames ?**
Le récepteur attend un numéro exact. Il le vérifie avant de déchiffrer. Ce numéro est aussi dans les
données authentifiées (AAD). Une trame rejouée, manquante ou modifiée ferme la session
(`test_replay_and_gap_rejected`, `test_counter_checked_before_decrypting`).

**10. Pourquoi pas de bascule vers le relais après la poignée de main ?**
La bascule n'est permise que pendant l'établissement de la connexion. Ensuite, une coupure termine la
session. Ainsi, un attaquant ne peut pas forcer un changement de chemin en pleine session. L'état
reste simple : pas de reprise, pas de risque de réutiliser un compteur. Il faut recommencer avec de
nouvelles clés et un nouveau SAS ([transport.py](../src/pyvault/transport.py) ;
`test_lost_connection_is_a_connectivity_exit_code`, [test_failures.py](../tests/test_failures.py)).

**11. Pourquoi TLS seul ne suffit-il pas ?**
TLS protège chaque liaison, pas le trajet complet. Avec un tunnel Cloudflare, TLS se termine chez
Cloudflare, puis les données arrivent au relais. Avec TLS seul, ces intermédiaires pourraient lire le
fichier. Le chiffrement de bout en bout les en empêche
([threat_model.md](threat_model.md), [ADR-001](decisions/ADR-001-transport-architecture.md)).

**12. À quoi sert HKDF ?**
Le secret X25519 ne sert pas directement de clé. HKDF-SHA256 en dérive deux clés, une par sens, liées
à l'empreinte de toute la poignée de main. Un changement de version ou de clé publique change donc
les clés (`test_key_schedule_matches_spec_recomputed_with_stdlib`,
[test_crypto.py](../tests/test_crypto.py)).

**13. Pourquoi un SHA-256 si GCM authentifie déjà ?**
GCM protège chaque trame. Le SHA-256 vérifie le fichier entier, avec sa taille et son nombre de blocs.
Le fichier ne reçoit son nom final qu'après cette vérification (`test_wrong_digest_or_size`,
[test_transfer.py](../tests/test_transfer.py)). Limite : l'empreinte est calculée sur les données
reçues. Le fichier n'est pas relu sur le disque.

**14. Quelle est la limite de mémoire, et comment l'avez-vous mesurée ?**
La limite est de 50 000 000 octets par pair. Sous Linux, un programme externe lit la mémoire
résidente (RSS) des vrais processus avec `psutil`, environ toutes les 10 ms
([measure_transfer.py](../benchmarks/measure_transfer.py)). Je ne soustrais pas la mémoire de départ
de Python. Pire cas, avec un fichier de 2 100 Mio : **49 061 888 octets**, donc une marge d'environ
1 Mo. Sous Windows, chaque processus lit lui-même son pic : **41 988 096 octets**. Ce script Windows
appelle le moteur directement, sans la question du SAS. Limite : sous Linux, un pic très bref entre
deux lectures peut échapper à la mesure.

**15. Pourquoi la mémoire n'augmente-t-elle pas avec le fichier ?**
Le programme lit, chiffre et envoie un bloc de 64 Kio à la fois. Les files d'attente sont bornées. Si
le récepteur est lent, l'émetteur attend : c'est la contre-pression. J'ai aussi trouvé un vrai
problème : le groupe de threads par défaut grandissait et dépassait la limite. Un seul thread disque
l'a corrigé ([DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md), M4 ; `test_disk_work_uses_one_thread`).

**16. Un pair malveillant peut-il écraser un fichier ou écrire ailleurs ?**
Il a peu de prise. Le nom reçu doit être un simple nom de fichier : pas de `/`, `\` ou `..`. Les
données vont dans un fichier `.part` privé. Un fichier existant n'est jamais remplacé
(`test_hostile_names_are_rejected`, `test_publish_never_overwrites`). En revanche, le contenu peut être
dangereux. PyVault ne l'ouvre pas, mais il ne l'analyse pas non plus.

**17. Qu'est-ce qui n'est pas vérifié ?**
La connexion directe sur un vrai réseau local, Windows natif entre deux ordinateurs, et les gros fichiers
entre deux réseaux. Le test entre deux réseaux a réussi par le relais, mais une seule personne regardait les
deux écrans. Il n'y a pas de preuve formelle du protocole, ni d'audit professionnel. La liste est dans
[test_results.md](test_results.md#not-run).

**18. Avez-vous utilisé une IA ?**
Oui, et le dépôt le dit. Claude Code a écrit du code, des tests et des documents. Il a aussi fait les
revues de sécurité ([security_review.md](security_review.md)) : une auto-revue le 22 décembre, puis
deux revues le 23 décembre par des agents qui n'avaient pas écrit le code. Elles n'ont trouvé aucun
problème critique ou élevé. Les problèmes trouvés sont corrigés et testés, sauf un risque accepté : un
correspondant approuvé peut presque remplir le disque. Cela reste une IA, pas un auditeur extérieur.

**19. Quel problème de sécurité vous a le plus appris ?**
Un client pouvait envoyer beaucoup de messages « ping » sans jamais lire les réponses. Le service
gardait ces réponses en mémoire. Avec des pings vides, il se bloquait complètement. Maintenant, une
connexion avec plus de 262 260 octets non lus est coupée
(`test_ping_flood_cannot_grow_the_write_buffer`, [test_signaling.py](../tests/test_signaling.py)). Leçon :
il faut aussi borner ce que la bibliothèque fait à ma place.

**20. Que feriez-vous ensuite ?**
D'abord un test de la connexion directe entre deux ordinateurs. Ensuite une revue par une personne
extérieure. Enfin, plus de marge sur la mémoire.

**21. Peut-on faire confiance au site web ?**
Seulement autant qu'à son hébergeur : il fournit le code à chaque visite et pourrait le modifier. Le code de
sécurité détecte un intrus au milieu, pas une page malhonnête. Sur mon ordinateur, l'hébergeur, c'est moi.
Pour un fichier sensible, la ligne de commande est préférable ([threat_model.md](threat_model.md)).

**22. Pourquoi MongoDB, et que contient-il ?**
Quatre informations par session du relais : le jour, l'issue, une tranche de taille et la durée. Ni nom, ni
adresse, ni code. La base refuse tout autre champ et efface après 90 jours. « finished » ne veut pas dire
« vérifié » : le résultat est chiffré, le service ne peut pas le lire.

## 6. Phrases à éviter

| Ne pas dire | Dire |
|---|---|
| « C'est inviolable. » | « Voici les attaquants que j'ai considérés, et les limites. » |
| « Ça marche sur tous les réseaux. » | « Le relais a marché entre deux réseaux Wi-Fi, avec des fichiers de 5 Mio. » |
| « L'attaquant a une chance sur un million. » | « Le code a un million de valeurs. Je n'ai pas de borne prouvée. » |
| « Le projet a été audité. » | « Il a été relu par une IA. Ce n'est pas un audit professionnel. » |
| « Le serveur ne sait rien. » | « Il voit des métadonnées, mais ni les clés ni le contenu. » |

## 7. L'historique, si le jury pose la question

L'historique est facultatif et désactivé par défaut. Il garde l'heure, le sens, le résultat, la taille,
le type de chemin et la durée, dans une petite base SQLite ([history.py](../src/pyvault/history.py)).
J'ai choisi de ne pas garder le nom du fichier, car il révèle souvent le sujet. Je ne garde pas non
plus le SHA-256 : une personne qui possède le même fichier pourrait prouver qu'il a été transféré. Un
test cherche les codes, les adresses et le nom dans la base brute et ne trouve rien
(`test_history_holds_nothing_private`, [test_cli_transfer.py](../tests/test_cli_transfer.py)).

