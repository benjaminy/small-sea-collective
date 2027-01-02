# Share a folder with a friend

Two people, each on their own computer and with their own storage, share a folder that both can change.
No company runs a server for this.
Your files go through your own cloud storage, encrypted before they leave your computer.

**This is research software.**
No specialist has reviewed its encryption, so don't put anything precious or private in it.

Allow about an hour, and stay in touch by chat or phone while you do it.
In this guide, Alice makes the team and Bob is invited.
Decide now who is who.

## What you each need

- A Mac or a Linux computer with [`uv`](https://docs.astral.sh/uv/getting-started/installation/) and [Git](https://git-scm.com/downloads)
- A Dropbox account or a Google Drive account. You each need your own, and a free one is enough.
  One of you can use Dropbox and the other Google Drive.
  For now, Google Drive also needs [two values from us](#to-use-google-drive).
- A private way to send each other long pieces of text, such as an encrypted chat or email

## 1. Start Small Sea (both)

    git clone https://github.com/benjaminy/small-sea-collective.git
    cd small-sea-collective
    uv run small-sea --folder ~/SmallSeaDemo

The first time, this downloads what it needs.
Then a page opens in your browser and asks your name.
Small Sea keeps everything about you in the folder `SmallSeaDemo`, in your home folder.

Leave the terminal open, because Small Sea runs only while it does.
Keep it running on both computers until the end of this guide.

Small Sea has two pages, and the terminal shows both addresses:

- the **Manager**, for you, your teams and your storage
- **Files**, for shared folders

### About PINs

Before a page may use your keys or your storage, Small Sea shows you a PIN and the page asks you to type it.
You'll do this three times today.
The PIN comes in a desktop notification, and in the terminal too.
It lasts five minutes. If it expires, click **Resend PIN**.

## 2. Connect your storage (both)

In the Manager:

1. At the top left, click **Connect** and type the PIN.
2. Under "Cloud storage", click **Connect Dropbox** or **Connect Google Drive**.
   Sign in on that company's page, and allow what it asks.
   Small Sea can use only its own folder on Dropbox, or only the files it makes on Google Drive.
   It can't see your other files.
3. You come back to the Manager. Wait until it says "Connected. Writing, reading and a teammate's reading all worked."

**Both are slow for this.**
Many of the steps below usually take 20 to 30 seconds, and sometimes a minute.
While the page says "Working…", it is working.

### To use Google Drive

Google lets only people on our list sign in for now, and its rules keep our sign-in values out of this public repository.
So send us the address of your Google account first.
We'll add you to the list and send you two values. Put them in a file named `providers.toml`, in the folder `.config/small-sea` in your home folder:

    [gdrive]
    client_id = "..."
    client_secret = "..."

Then reload the Manager. Without both values, it doesn't show **Connect Google Drive**.

Google's permission lasts seven days. After that, sign in again the same way.

## 3. Make a team and invite your friend

You pass three long codes back and forth.
Copy each one whole. The last one is about 20,000 characters, so if your chat cuts it short, send it by email or in a file.
Send them privately, because they are what lets someone into your team.

1. **Alice** types a team name at the bottom left of the Manager and clicks **+**.
   The team's page opens. Type the PIN there, and wait for "Hub session active".
2. **Alice** goes to "Step 1 of invitation" on that page, types Bob's name, and clicks **Create invitation**.
   She sends Bob the code that appears.
3. **Bob** pastes it under "Accept invitation", near the bottom of his Manager, and clicks **Accept invitation**.
   The team's page opens. He types the PIN there, and sends Alice the code that appears.
4. **Alice** pastes it under "Step 3 of invitation" and clicks **Complete acceptance**.
   She sends Bob the last code.
5. **Bob** pastes it in the box that says "Paste admission package token here" and clicks **Import admission package**.

Bob is in the team when his page says "Admission package imported."

## 4. Share a folder

1. **Both** open Files, at the address in the terminal.
   Type the team's name exactly as Alice did, click **Connect team**, and type the PIN.
2. **Alice** types a name such as `recipes` next to **Add niche**, and clicks it.
   (Files calls a shared folder a *niche*, and your own copy of it a *checkout*.)
3. **Alice** clicks the folder's name.
   Under "Checkout", she types `~/small-sea-demo` and clicks **Attach checkout**.
   Files makes that folder.
   **Use a new or empty folder**, because **Publish** sends your team everything in it.
   If Files says the folder already has something in it, type another name, such as `~/small-sea-demo-2`.
4. **Alice** puts a small text file in the folder, and clicks the folder's name in Files again so that the page notices.
   Then she clicks **Publish**, which records the change on her computer,
   and after that **Push**, which sends it to her storage.
5. **Bob** clicks **Look again** until he sees "recipes shared by Alice".
   He changes the suggested place for his copy to `~/small-sea-demo` and clicks **Open folder**.

Bob now has Alice's file.

## 5. Change it from both sides

Nothing arrives by itself. You send your changes, and your friend brings them in.

**To send:** change files in your folder as you normally would.
In Files, click the folder's name, then **Publish**, then **Push**.

**To bring in:** click the folder's name, then **Check For Updates** beside your friend's name.
Files lists what would change in your folder.
If that looks right, click **Merge Changes**.

Try it with Bob adding a file and Alice bringing it in.

### When you both change the same line

Try this on purpose:

1. **Both** change the same line of the same text file, differently, and then publish and push.
2. **Bob** checks for updates. Files says "Needs you" beside that file. He clicks **Merge Changes**.
3. The file in his folder now has both versions, marked like this:

       <<<<<<< HEAD
       salt, Bob
       =======
       salt, Alice
       >>>>>>> 8cb980e7…

4. **Bob** edits the file to say what it should, and deletes the three marker lines.
   Then he publishes and pushes.
5. **Alice** checks for updates and merges. You both have the version that Bob settled on.

## When something goes wrong

- **A page says "Still working."** Leave it for a minute or two.
  If you reload, the work goes on, but the new page doesn't say so.
- **You missed a PIN.** Look in the terminal, or click **Resend PIN**.
- **Bob doesn't see Alice's folder.**
  Check that Small Sea is running on both computers and that Alice clicked **Push**.
  Wait a minute and click **Look again**, because each computer checks for news about once a minute.
- **Files says "This computer doesn't know yet who signed these changes".**
  This is normal the first time each of you pushes, until the other computer hears about the new signing key.
  Wait a minute or two, then click the same button again.
- **You stopped Small Sea.** Run `uv run small-sea --folder ~/SmallSeaDemo` again, in the folder `small-sea-collective`. Your teams and folders are still there.
  In the Manager, click **Connect** and type the PIN, then open the team's page and do the same there.
  Until then, neither of you hears the other's news about the team.
- **Something else.** What each program printed is in `~/SmallSeaDemo/logs`.
  Read it before you send it to anyone, since it names your teams and files.

## How to delete everything

Your friend keeps their own copies, whatever you delete.

1. In the terminal, press Ctrl-C.
2. Delete the `SmallSeaDemo` folder in your home folder. It holds your identity and keys, and you can't get them back.
3. Delete the folder you made for this demo, `small-sea-demo` in your home folder, and the copy of this repository.
   Look inside first, in case you put something there that you want to keep.
4. **If you have ever used Small Sea with this Dropbox or Google account for anything else, stop here.**
   Everything that Small Sea stores there has similar names, so you could delete the wrong team's files.
   Leave it all, and ask us.
5. If you used the account only for this demo:
   - In Dropbox, delete Small Sea's folder, which is inside `Apps`.
     In Dropbox's settings, under connected apps, disconnect Small Sea.
   - In Google Drive, delete the folders whose names start with `small-sea-`.
     In your Google account's settings, under connections to other apps, remove Small Sea.

## Tell us

We most want to know where you hesitated, what you expected to happen, and when you thought it was broken.
