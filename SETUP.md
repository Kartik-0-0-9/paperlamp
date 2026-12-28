# Setting up Paperlamp on Ubuntu

It takes about ten minutes, most of it downloading. You need Ubuntu 22.04 or newer, an internet connection and about 1 GB of space.

## 1. Get it

Open a terminal and run:

```bash
cd ~ && git clone https://github.com/Kartik-0-0-9/paperlamp.git && cd paperlamp
```

If it says `git` isn't there, run `sudo apt install git` first.

## 2. Install it

```bash
bash install.sh
```

If an Ubuntu package is missing, it prints the exact command to run. This one covers them all:

```bash
sudo apt install python3-venv libegl1 libgl1 libfontconfig1
```

At the end it offers the natural voice, about 140 MB. Say yes unless your connection is slow. Without it the voice is robotic.

## 3. Watch the sample

```bash
./paperlamp
```

Your browser opens the page. The HalluPrism sample plays right away, without a key. Press Ctrl+C in the terminal to stop.

## 4. Add your free Google key

1. Open https://aistudio.google.com/apikey and sign in with your Google account.
2. Read Google's terms, and accept them if you agree. You must be 18 or older.
3. Press **Create API key** and copy it.
4. Leave billing off. Without billing, Google can't charge you.
5. Back in the terminal, run this and paste the key:

```bash
./paperlamp key
```

Nothing shows while you paste. That is on purpose.

## 5. Make your first videos

Run `./paperlamp`, paste an arXiv link and press **Make the videos**. The first video takes a few minutes. You can close the page while it works, but keep the terminal open.

Choose how many of each kind you want, from 0 to 5. Fewer videos use fewer free requests.

## How free is it?

The app, the voices and the drawing cost nothing. Google's free key has a daily limit:

- One paper with six videos uses about 7 requests, and up to 19 if many scenes need fixing.
- Google doesn't publish the free daily numbers. You can see yours at https://aistudio.google.com/rate-limit
- When one model's limit is used up, Paperlamp moves to the next free model.
- When all are used up, it keeps every finished video and carries on after the reset, if the app is open. The reset is around 1:30 PM India time in winter and 12:30 PM in summer.

## If something goes wrong

Start with this. It says what works, what is missing and how to fix it:

```bash
./paperlamp check
```

- **"Something is already using port 8765":** Paperlamp is open in another terminal. Use that one, or close it first.
- **A video was left out:** its scene didn't pass the checks. Open the paper's page and press Try again.
- **"None of the models in the settings are offered any more":** Google renamed them. The message lists the current names. Put them in `settings.json`, as shown in README.md.
- **The natural voice doesn't work:** run `./paperlamp voice` again. The basic voice always works.

### If the lock fails

The drawing process locks itself in before it reads anything. This needs Linux 5.13 or newer, which Ubuntu 22.04 and later have. If `./paperlamp check` says the lock doesn't work, update Ubuntu first.

If you still want to use it, start it like this:

```bash
PAPERLAMP_ALLOW_PARTIAL_LOCK=1 ./paperlamp
```

The AI still can't run code, because it only fills in forms. You lose the second layer of protection.

## Removing it

```bash
./paperlamp forget-key
```

Then delete the `paperlamp` folder, `~/.config/paperlamp` and `~/.local/share/paperlamp`. To cancel the key at Google too, delete it at https://aistudio.google.com/apikey
