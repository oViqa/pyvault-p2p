# PyVaultP2P user guide

English translation of [guide_utilisateur_fr.md](guide_utilisateur_fr.md).

PyVault sends **one file** to **one person**, end-to-end encrypted. It is an academic prototype: do not
use it for sensitive data.

Status on 1 January 2027: the transfer works on a single computer and, through the relay, between two
networks ([results](test_results.md#two-network-test)).

## 1. Installation

You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/getting-started/installation/). The
commands are the same in PowerShell (Windows) and in a Linux terminal:

```
git clone REPOSITORY-ADDRESS pyvault-p2p
cd pyvault-p2p
uv sync --locked
uv run pyvault --version
```

Replace `REPOSITORY-ADDRESS` with the address of the Git repository. The last command prints
`pyvault 0.1.0`. If you have a zip archive, unzip it instead of running `git clone`.

| System | What was tested |
|---|---|
| Linux (WSL2, Ubuntu 24.04) | Installation with `uv sync --locked`, then the commands of sections 2 to 4, directly and through the relay ([results](test_results.md)) |
| Windows 11 | Installation from the zip with `uv`, test suite, and transfers with WSL2, all on the same PC. Installation on another PC is **not verified**. |

Run all the following commands in the `pyvault-p2p` folder.

## 2. Send a file on a single computer

Open three terminals.

**Terminal 1, the service.** Leave it open:

```
uv run pyvault serve
```

**Terminal 2, the sender:**

```
uv run pyvault send myfile.pdf
```

It prints a room code, for example `Room code: 739-412`. This code is valid for 300 seconds and works
only once.

**Terminal 3, the receiver.** Replace `XXX-XXX` with the code shown:

```
uv run pyvault receive XXX-XXX
```

The file arrives in the `received` folder. To choose another one, add `--out FOLDER`.

## 3. Compare the safety code

Only the **receiver's** terminal shows a second code, with a space in the middle:

```
Safety code:  NNN NNN
Did they say that it matches? [y/N]
```

1. The receiver reads the **six digits** aloud, in person or by phone. Do not use a chat: an attacker
   could change the message.
2. The sender **types** what they hear. The sender's screen never shows the code, so nobody can approve
   without listening. There are three tries, for typing mistakes.
3. It is accepted: the sender says so, and the receiver types `y`, then Enter.
4. It is refused although it was read and typed correctly: stop on both sides. Nothing is sent.

You have 90 seconds. Enter alone means "no".

| Code | Example | Purpose |
|---|---|---|
| Room code | `739-412` (hyphen) | Find the other person |
| Safety code | `NNN NNN` (space) | Check that nobody intercepts the exchange |

## 4. Result

- The sender prints `SENT`, then `The receiver verified and saved the file.`
- The receiver prints `RECEIVED`, with the path of the file.
- Both print the same `sha256` digest.

An existing file is **never overwritten**: the new one is called `myfile (1).pdf`. An incomplete or
modified file is not saved ([file_manager.py](../src/pyvault/file_manager.py)).

If you press Ctrl+C, or close the terminal on Linux, the temporary file is deleted. After a power cut,
or if you close the window on Windows, a `.pyvault-….part` file may remain in the destination folder.
It is incomplete: delete it.

To stop the service, press Ctrl+C in terminal 1. The message `cancelled` is normal.

### Keep a history (optional)

By default, PyVault records nothing about your transfers. To keep a record, add `--history`:

```
uv run pyvault send myfile.pdf --history
uv run pyvault history list
uv run pyvault history clear
```

The history stays on your computer. It contains the time (UTC), direction, result, size, path type and
duration. It does **not** contain the file name, the codes or the addresses. `clear` asks for
confirmation and does not delete your files. The `history.db` file is in `~/.local/share/pyvault`
(Linux) or `%LOCALAPPDATA%\pyvault` (Windows).

## 5. Useful options

| Option | Commands | Effect |
|---|---|---|
| `--server URL` | `send`, `receive` | Address of the service. Default: the `PYVAULT_SERVER` variable, else `ws://127.0.0.1:8765`. |
| `--transport auto\|direct\|relay` | `send`, `receive` | Network path. `auto` tries direct, then the relay. |
| `--out FOLDER` | `receive` | Destination folder |
| `--access-prompt` | `send`, `receive` | Asks for the access secret without showing it |
| `--history` | `send`, `receive` | Adds this transfer to the local history |
| `--bind IP`, `--advertise IP` | `send` | Listening interface and advertised address for a direct connection |
| `--allow-direct-net NETWORK` | `receive` | Network allowed for a direct connection. Default: this computer only. |
| `--port PORT` | `serve` | Port of the service, for example if 8765 is in use |

Full help: `uv run pyvault send --help`, and the same for the other commands.

## 6. Between two networks

The procedure is in [demo.md](demo.md). It uses a free temporary Cloudflare tunnel, an access secret,
and files of at most 50 MB. It was run on
1 January 2027 with 5 MiB files, in both directions.

### With the website

`scripts/web_demo.sh` starts MongoDB and the website on <http://localhost:8765/>. Open it in two Chrome
windows: "Send a file" in one, "Receive" in the other. Read the safety code in the second window,
type it in the first, then approve in the second. Limit: 50 MiB. Setup and details: [web_guide.md](web_guide.md).

## 7. Exit codes

To read the code: `echo $?` on Linux, `$LASTEXITCODE` in PowerShell. Source:
[exceptions.py](../src/pyvault/exceptions.py).

| Code | Meaning | What to do |
|---|---|---|
| 0 | Success | Nothing |
| 2 | Wrong usage: option, malformed code, port in use, no real terminal | Correct the command |
| 3 | Safety code refused or not answered in time, or `history clear` cancelled | Start again. If the codes still differ, do not send. |
| 4 | Service unreachable, room refused or connection lost | Check the service and the address, then start again |
| 5 | Protocol or authentication error, or stopped by the other side | Ask the other person, then start again |
| 6 | Damaged file, so not saved | Start again |
| 7 | File or disk problem | Check the name, the permissions and the free space |
| 8 | File sent, but not confirmed | Ask the receiver whether they have the file |
| 130 | Stopped by Ctrl+C | Nothing. On Windows, Ctrl+C at the safety code question gives 3. |

## 8. Common errors

| Message | Cause | Solution |
|---|---|---|
| `cannot reach rendezvous service` | The service is stopped, or the address is wrong | Run `uv run pyvault serve` |
| `server URL must start with ws:// or wss://` | Address in `http://` or `https://` | Replace `https://` with `wss://` |
| `rendezvous refused: room_unavailable` | Wrong, already used or expired code | Run `send` again and use the new code |
| `rendezvous refused: expired` | Nobody joined the room within 300 s | Run `send` again |
| `rendezvous refused: access_denied` | Wrong or missing access secret | Add `--access-prompt` and enter the secret again |
| `rendezvous refused: rate_limited` | Too many attempts in one minute | Wait one minute |
| `cannot listen on ... address already in use` | The port is already taken | Stop the other service, or use `serve --port 8766` with `--server ws://127.0.0.1:8766` on both sides |
| `run this in an interactive terminal` | The answer comes from a pipe or a script | Use a real terminal |
| `file name contains too many spaces in a row` | Three or more spaces in a row, which could hide the real extension | Rename the file |
| `room code must be six digits` | Incomplete code | Copy all six digits |
| `cannot open the file` | Wrong path or insufficient permissions | Check the path. Use quotes if it contains spaces. |
| `no permitted direct candidate was reachable` | A direct connection is impossible | Use `--transport auto` or `relay` on both sides |
