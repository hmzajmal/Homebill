# Homebill

Your home bills, made easy. Shows LESCO electricity and Sui Northern gas bills in one place, as a small Mac app and [on the web](https://homebill.vercel.app).

- Add a bill number once. Type the code from the picture, and the bill opens.
- See the amount and due date, open the full bill again, or download it as a PDF.
- Group bills by home, and see what each home still owes.

## On the web

`app.html` is the same page in both. On the web, `web.js` keeps the bills in the person's own browser and `api/` gets gas bills from Sui Northern. LESCO doesn't answer servers abroad, so electricity bills open on LESCO's own site and the amount is typed in.

## Start it on a Mac

Double-click `Bills.command`. It needs Python 3, and nothing else to install. Downloading a PDF needs Google Chrome.

## Privacy

On the web, bills are saved only in your browser. A gas number and its bill pass through the server when you ask for the bill, and are not stored there.

On a Mac, everything stays on your Mac. Your bill numbers (`meters.json`) and saved bills (`saved/`) are never part of this repository.

Homebill is not an official app of LESCO or Sui Northern. Their names and logos belong to them.
