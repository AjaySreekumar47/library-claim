# Create a private repository

No remote repository has been created or published by this packaging task.

1. In GitHub, create a new repository named `library-claim-takehome` and choose
   **Private**. Do not add a generated README if pushing these existing files.
2. Upload the **contents** of this `library-claim-source` directory: root README.md,
   .gitignore, PRIVATE_REPO_SETUP.md and the complete app/ folder. Do not upload the
   parent submission/ directory or the separate demo ZIP. If using browser upload,
   verify app/.env.example was included; hidden files may require manual selection.
3. Alternatively, after creating the private repository, run from this directory:

```powershell
git init
git add README.md .gitignore PRIVATE_REPO_SETUP.md app
git diff --cached --stat
git commit -m "Package independent library claim take-home"
git branch -M main
git remote add origin <YOUR_PRIVATE_REPOSITORY_URL>
git push -u origin main
```

4. In repository **Settings > Collaborators**, invite Alok's GitHub account and any
   requested reviewers. Confirm the invitation is accepted; a private URL alone
   does not grant access. Replace the repository placeholder in your reply with the
   actual URL. Do not send a personal access token.
5. Share the Loom link with viewing enabled for Alok (or anyone with the link if
   appropriate). Send small-live-demo (2).zip separately as an attachment or a
   reviewer-accessible download. It must retain its original SHA-256.

The source ZIP is a backup to the private repo, not the demo packet. Reviewers can
inspect supplied outputs without API credentials; rerunning Live needs their own
Gemini credentials. No production eBay offer retrieval was completed.
