# Cahier des charges : PyVaultP2P

État au 1er janvier 2027. Projet académique de cybersécurité (ENSA). Site web : échéance du 1er janvier 2027.

> Prototype académique. Il n'a pas fait l'objet d'un audit de sécurité professionnel.

Les exigences reprennent [requirements.md](requirements.md), avec les mêmes identifiants. La mention
**non vérifié** signale ce qui n'a pas été testé.

## 1. Contexte et problématique

Deux personnes veulent s'échanger un fichier. Elles sont souvent derrière un NAT ou un CGNAT, donc
une connexion directe entre leurs ordinateurs est souvent impossible
([ADR-001](decisions/ADR-001-transport-architecture.md)). Il faut alors un intermédiaire, et cet
intermédiaire n'est pas digne de confiance ([threat_model.md](threat_model.md)).

La problématique est la suivante : **comment envoyer un fichier par un réseau et un relais non
fiables, sans compte ni mot de passe, en gardant la confidentialité, l'intégrité et une
authentification vérifiable par les deux personnes ?**

## 2. Objectifs

1. Transférer un fichier chiffré de bout en bout entre deux ordinateurs.
2. Laisser les deux personnes vérifier qu'aucun attaquant ne s'est placé entre elles.
3. Fonctionner en connexion directe, ou par un relais qui ne stocke rien.
4. Traiter de gros fichiers avec une mémoire bornée.
5. Ne rien coûter (0 MAD).

## 3. Périmètre

**Inclus**

- Un service unique, `pyvault serve`, avec le rendez-vous (`/signal`) et le relais (`/relay`) :
  [signaling_server.py](../src/pyvault/signaling_server.py), [relay.py](../src/pyvault/relay.py).
- Les commandes `pyvault send` et `pyvault receive`, pour un fichier par session :
  [cli.py](../src/pyvault/cli.py).
- Une sonde de connectivité, `pyvault probe`. Elle envoie des données synthétiques **non chiffrées**
  et ne transfère aucun fichier : [diagnostics.py](../src/pyvault/diagnostics.py).
- Un historique local facultatif, désactivé par défaut (`--history`). Il garde l'heure, le sens, le
  résultat, la taille, le type de chemin et la durée. Il ne garde ni nom de fichier, ni empreinte, ni
  code, ni adresse : [history.py](../src/pyvault/history.py),
  `test_history_holds_nothing_private` ([test_cli_transfer.py](../tests/test_cli_transfer.py)).
- Un site web, `pyvault serve --web` : d'un navigateur à l'autre, ou entre un navigateur et la ligne de
  commande, avec le même protocole v2, jusqu'à 50 Mio : [web_guide.md](web_guide.md),
  [ADR-005](decisions/ADR-005-web-client.md).
- Des statistiques anonymes facultatives dans MongoDB (`--stats`) : jour, issue, tranche de taille et
  durée des sessions du relais, pendant 90 jours : [stats.py](../src/pyvault/stats.py).

**Hors périmètre**

- Une application de bureau. Elle était facultative et a été écartée ; le site web la remplace.
- Un hébergement permanent du site, et des comptes d'utilisateurs.
- La reprise d'un transfert interrompu : toute erreur termine la session
  ([peer_transfer.py](../src/pyvault/peer_transfer.py)).
- Les identités permanentes, l'anonymat et la résistance complète à l'analyse de trafic
  ([threat_model.md](threat_model.md), « Out of scope »).
- La protection d'un ordinateur déjà compromis, et la garantie de disponibilité (même source).
- La traversée de NAT par UDP (*hole punching*), reportée dans l'ADR-001.

## 4. Exigences fonctionnelles

« Vérifié (local) » signifie : testé sur un seul ordinateur. Cela ne prouve rien sur deux réseaux.

| ID | Exigence | Module | Preuve | État |
|---|---|---|---|---|
| FR1 | L'émetteur valide le chemin du fichier, crée un nouveau salon et attend un seul récepteur. | [signaling_server.py](../src/pyvault/signaling_server.py), [signaling_client.py](../src/pyvault/signaling_client.py) | [test_signaling.py](../tests/test_signaling.py) : `test_pairing_consumes_room`, `test_two_simultaneous_joiners_exactly_one_wins`, `test_room_expires` ; [test_cli_transfer.py](../tests/test_cli_transfer.py) : `test_missing_file_fails_before_pairing` | Vérifié (local) |
| FR2 | Le récepteur entre le code, choisit un chemin réseau qui fonctionne et enregistre le fichier vérifié. | [transport.py](../src/pyvault/transport.py), [peer_transfer.py](../src/pyvault/peer_transfer.py), [file_manager.py](../src/pyvault/file_manager.py) | [test_transfer.py](../tests/test_transfer.py) : `test_transfer_over_real_transports` ; [test_transport.py](../tests/test_transport.py) : `test_probe_paths`, `test_auto_falls_back_to_relay_when_direct_unreachable` | Vérifié (local) |
| FR3 | Les codes de sécurité (SAS) sont identiques et les deux personnes approuvent avant l'envoi de toute métadonnée. | [handshake.py](../src/pyvault/handshake.py), [peer_transfer.py](../src/pyvault/peer_transfer.py) | [test_handshake.py](../tests/test_handshake.py) : `test_nothing_but_confirmation_before_approval`, `test_one_refusal_declines_both` ; [test_transfer.py](../tests/test_transfer.py) : `test_refused_code_reveals_nothing` | Vérifié (local) |
| FR4 | Le fichier est découpé en blocs de 65 536 octets, le dernier bloc est borné et le débit s'adapte au récepteur (contre-pression). | [protocol.py](../src/pyvault/protocol.py), [transport.py](../src/pyvault/transport.py) | [test_protocol.py](../tests/test_protocol.py) : `test_full_chunk_sizes_match_spec` ; [test_transfer.py](../tests/test_transfer.py) : `test_edge_sizes`, `test_50_mb` | Vérifié (local) |
| FR5 | Les deux côtés calculent le SHA-256 au fil de l'eau. Le fichier est vérifié avant d'être publié. | [file_manager.py](../src/pyvault/file_manager.py), [peer_transfer.py](../src/pyvault/peer_transfer.py) | [test_transfer.py](../tests/test_transfer.py) : `test_wrong_digest_or_size` ; [test_file_manager.py](../tests/test_file_manager.py) | Vérifié (local) |
| WEB1 | Le navigateur est compatible avec le protocole v2, dans les deux sens. | [web/js](../src/pyvault/web/js/) | [test_browser_interop.py](../tests/test_browser_interop.py) | Vérifié (local, Chrome) |
| WEB2 | Dans le navigateur aussi : deux approbations avant les métadonnées, et « Save » seulement après la vérification SHA-256. | [web/js](../src/pyvault/web/js/) | [exchange.test.mjs](../tests/web/exchange.test.mjs) | Vérifié (local, Chrome) |
| WEB3 | Les statistiques sont anonymes et une panne de MongoDB n'arrête aucun transfert. | [stats.py](../src/pyvault/stats.py) | [test_stats.py](../tests/test_stats.py) | Vérifié (local) |

## 5. Exigences non fonctionnelles

| ID | Exigence | Module | Preuve | État |
|---|---|---|---|---|
| NFR1 | Le rendez-vous reçoit un minimum de métadonnées. Le relais ne stocke rien. | [signaling_server.py](../src/pyvault/signaling_server.py), [relay.py](../src/pyvault/relay.py) | [test_signaling.py](../tests/test_signaling.py) (schéma des messages), [test_relay.py](../tests/test_relay.py) | Vérifié (local) |
| NFR2 | Une nouvelle paire de clés X25519 par tentative, et une clé dérivée par HKDF pour chaque sens. | [crypto_engine.py](../src/pyvault/crypto_engine.py) | [test_crypto.py](../tests/test_crypto.py) : `test_key_schedule_matches_spec_recomputed_with_stdlib` ; [test_handshake.py](../tests/test_handshake.py) : `test_keys_and_nonces_are_fresh_per_attempt` | Vérifié (local) |
| NFR3 | AES-256-GCM, nonces uniques, numéro de séquence authentifié sur 8 octets, ordre imposé. | [crypto_engine.py](../src/pyvault/crypto_engine.py) | [test_crypto.py](../tests/test_crypto.py) : `test_record_layout_matches_spec`, `test_replay_and_gap_rejected`, `test_counter_checked_before_decrypting` | Vérifié (local) |
| NFR4 | Moins de 50 000 000 octets de mémoire résidente (pic RSS) par pair, sans interface graphique. | [benchmarks/](../benchmarks/) | Pire cas mesuré, fichier de 2 100 Mio : 49 061 888 octets (Linux) et 41 988 096 octets (Windows). Voir [test_results.md](test_results.md#memory-and-speed). | Vérifié (local), marge faible sous Linux |

## 6. Contraintes

- **Budget : 0 MAD.** Ni VPS, ni nom de domaine, ni Docker, ni API payante, ni essai gratuit
  ([costs.md](costs.md)).
- **Délai :** 30 décembre 2026 pour la ligne de commande, 1er janvier 2027 pour le site web.
- **Langage :** Python 3.11 ou plus ([pyproject.toml](../pyproject.toml)), et JavaScript sans framework pour le site.
- **Cryptographie :** seulement les primitives de la bibliothèque `cryptography`, aucun algorithme
  maison ([crypto_engine.py](../src/pyvault/crypto_engine.py)). Dans le navigateur, seulement Web Crypto.
- **Aucun mode dégradé :** pas d'envoi en clair, pas d'option pour ignorer la vérification
  ([cli.py](../src/pyvault/cli.py)). Une réponse envoyée par un tube (*pipe*) est refusée
  ([test_cli.py](../tests/test_cli.py) : `test_piped_answer_is_refused`).

## 7. Architecture retenue

```
Émetteur ──── JSON d'appairage ────▶ /signal ◀──── JSON d'appairage ──── Récepteur
Émetteur ◀════════════ TCP direct : trames v2 ════════════▶ Récepteur
Émetteur ◀═══ trames v2 ═══▶ /relay ◀═══ trames v2 ═══▶ Récepteur   (si le direct échoue)
```

`/signal` et `/relay` se trouvent dans le même processus et sur le même port. Les deux chemins
transportent les mêmes trames chiffrées. Diagrammes : [architecture.md](architecture.md). Format des
trames : [protocol.md](protocol.md).

### Décisions et alternatives écartées

| Décision | Alternatives écartées | Raison |
|---|---|---|
| [ADR-001](decisions/ADR-001-transport-architecture.md) : TCP direct, puis relais WebSocket | TCP direct seul ; *hole punching* UDP ; service P2P tiers | Le direct seul échoue souvent derrière un NAT. Le *hole punching* UDP ne fournit pas de TCP. |
| [ADR-002](decisions/ADR-002-wire-v2.md) : protocole v2 | Format initial à cinq trames | Le format initial n'avait ni engagement, ni version, et ne numérotait que les données. |
| [ADR-003](decisions/ADR-003-sas-authentication.md) : code court comparé par les personnes, adapté du *Numeric Comparison* de Bluetooth | Empreinte tronquée de l'échange ECDH ; PAKE ; engagement de type ZRTP | Avec une simple empreinte, un attaquant actif peut chercher une collision. Un PAKE demande un mot de passe partagé, et `cryptography` n'en fournit pas. L'ADR compare aussi ZRTP, sans noter de motif de rejet. |
| [ADR-004](decisions/ADR-004-zero-cost-demo.md) : tunnel Cloudflare temporaire pour la démonstration | Hébergement payant | Budget nul. Solution de repli : démonstration locale. |
| [ADR-005](decisions/ADR-005-web-client.md) : le navigateur chiffre lui-même, MongoDB pour les statistiques | Chiffrement par le serveur ; framework ou script tiers | Un chiffrement par le serveur ne serait plus de bout en bout. |

## 8. Modèle de menace (résumé)

Version complète : [threat_model.md](threat_model.md). Les deux ordinateurs sont supposés sains. Le
réseau, le rendez-vous, le relais et le tunnel ne sont **pas** dignes de confiance.

| Attaquant | Protection | Risque résiduel |
|---|---|---|
| Observateur passif | Contenu et métadonnées chiffrés en AES-256-GCM | Il voit les adresses IP, les horaires et la taille approximative. |
| Attaquant actif (homme du milieu) | Engagement avant révélation, comparaison du SAS, compteurs exacts | La protection dépend d'une comparaison honnête. Aucune borne prouvée n'est annoncée pour notre adaptation. |
| Rendez-vous malveillant | Aucune clé dans la signalisation ; réseaux directs autorisés explicitement | Déni de service. Il sait qui parle à qui, et quand. |
| Relais ou tunnel malveillant | Chiffrement de bout en bout | Déni de service, analyse de trafic. |
| Personne qui devine le code du salon | Code à usage unique, 300 s, limitation de débit, puis SAS | Elle peut prendre la place du récepteur, mais il lui faut encore l'accord de l'émetteur. |
| Pair authentifié malveillant | Validation stricte du nom, des tailles et de l'ordre | Il peut envoyer un fichier dangereux mais bien formé. |
| Hébergeur de la page web, ou tunnel qui la transmet | Aucune pour une page hébergée. Sur son propre ordinateur, on est soi-même l'hébergeur. | **Il peut modifier le code de la page et lire le fichier.** Comparer les codes ne le détecte pas. |

## 9. Planning réel

Sources : [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md), [implementation_plan.md](implementation_plan.md)
et l'historique Git.

| Date | Travail | État |
|---|---|---|
| 21 déc. | Conception, ADR, modèle de menace, spécification du protocole (M0) | Fait |
| 21 déc. | Rendez-vous, relais, transports, sonde (M1, en avance) | Fait |
| 22 déc. | Corrections, moteur cryptographique et poignée de main (M2), premier essai sous Windows, auto-revue (M2.1) | Fait |
| 23 déc. | Transfert de fichiers (M3), cas d'échec et mémoire au-delà de 2 Gio (M4, prévu le 25) | Fait |
| 26 déc. | Test entre deux réseaux (M5). La sonde était prévue le 22, mais aucun second ordinateur n'était disponible. | Fait le 1er janvier 2027, par le relais |
| 23 déc. | Revues de sécurité, corrections et historique (M6, prévu le 27) | Fait |
| 23 déc. | Documents en français, installation propre depuis le zip sur ce PC (M7, prévu les 28–29) | Fait. L'archive finale est refaite après le test entre deux réseaux. |
| 1er janv. | Site web, MongoDB, tests dans Chrome, archive avec le site | Fait, sur un seul ordinateur |

## 10. Critères d'acceptation

| Critère | Exigences | Preuve | Résultat |
|---|---|---|---|
| Un fichier arrive identique, en direct et par le relais | FR1, FR2, FR5 | `test_transfer_over_real_transports`, `test_send_and_receive` | PASS (local) |
| Un refus d'un seul côté arrête les deux et n'enregistre rien | FR3 | `test_one_refusal_declines_both`, `test_refused_code_reveals_nothing` | PASS |
| Les tailles limites sont correctes (0, 1, 65 535, 65 536, 65 537 octets, 50 Mo) | FR4 | `test_edge_sizes`, `test_50_mb` | PASS |
| Un bloc modifié n'est jamais enregistré | FR5, NFR3 | `test_tampered_chunk_saves_nothing` | PASS |
| Un homme du milieu complet produit deux codes différents | FR3 | `test_full_mitm_gives_different_safety_codes` | PASS |
| Le pic de mémoire reste sous 50 000 000 octets | NFR4 | [test_results.md](test_results.md#memory-and-speed) | PASS (local) |
| Transfert entre deux ordinateurs et deux réseaux | FR2 | [test_results.md](test_results.md#two-network-test), procédure : [demo.md](demo.md) | PASS le 1er janvier 2027 (relais, 5 Mio, dans les deux sens) |
| Un fichier arrive identique entre deux navigateurs, et entre un navigateur et le moteur Python | WEB1, WEB2 | `test_browser_interop.py` | PASS (local, Chrome) |

## 11. Limites

- **Site web :** testé seulement dans Chrome, sur un seul ordinateur. **Non vérifiés** : Firefox, Safari,
  téléphone réel, deux ordinateurs. Son code n'a pas eu de revue de sécurité séparée.
- Le test entre deux réseaux a utilisé le relais, deux systèmes Linux et des fichiers de 5 Mio. Une
  seule personne a comparé les codes sur les deux écrans. **Non vérifiés** : la connexion directe sur un
  vrai réseau local, Windows natif entre deux ordinateurs, les gros fichiers entre deux réseaux
  ([status.md](status.md)).
- L'adaptation du protocole n'a **pas de preuve de sécurité** (ADR-003).
- Les [revues de sécurité](security_review.md) ont été faites par une IA : une auto-revue le
  22 décembre, puis deux revues le 23 décembre par des agents qui n'avaient pas écrit le code. Elles
  n'ont trouvé aucun problème critique ou élevé. Ce n'est pas un audit professionnel.
- Un correspondant approuvé mais malveillant peut presque remplir le disque : c'est un risque accepté.
- La marge mémoire est faible sous Linux : 49,1 Mo pour une limite de 50 Mo.
- Python ne garantit pas l'effacement des clés en mémoire
  ([crypto_engine.py](../src/pyvault/crypto_engine.py)).
- Le relais limite une session à 8 Gio, ou à 64 Mio avec `--public-demo`
  ([config.py](../src/pyvault/config.py)).

