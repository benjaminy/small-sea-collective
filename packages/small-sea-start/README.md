# Start Small Sea

From the repository's root:

    uv run small-sea

This starts the Hub, the Manager and Files, and opens the Manager in your browser.
The first time, it asks your name and sets you up.
Every team you make starts with Files turned on.
Ctrl-C stops all three.
If one of them stops by itself, the command shows the end of its log and stops the others.

## Where things are

Everything is in `~/SmallSea`, or in the folder that you give with `--folder`.
To start over, stop Small Sea and delete that folder.
Folders that you share with Files stay wherever you put them.

| Path | What it holds |
| --- | --- |
| `core/` | Your identity, keys, teams and storage credentials. The Hub and the Manager use it. |
| `files/` | Files' own data |
| `files.toml` | Files' settings and sessions |
| `settings.json` | Your participant ID, and the port each program uses |
| `logs/` | What each program printed |

Only your account on the computer can open the folder.

## PINs

When an app asks to connect, the Hub shows a PIN in a desktop notification.
A notification can fail to appear without the Hub finding out, so this command also shows the PIN in its terminal.
PINs shown there are not written to the logs.

## Two people on one computer

Give each person a folder:

    uv run small-sea --folder ~/alice
    uv run small-sea --folder ~/bob

The first run picks free ports and remembers them.
Start both while setting them up, so that they don't pick the same ones.
