# Alexa skill (Echo speakers and Echo Show)

Lets you say things like:

- "Alexa, ask quran recitations to play Surah Al-Kahf"
- "Alexa, ask quran recitations to play Surah Yasin by Mishary Alafasy"
- "Alexa, ask quran recitations to play Mukhtar Al-Hajj"
- while playing: "Alexa, pause / resume / next / previous", or the Echo's buttons

It plays straight from the site, carries on with the same reciter's next surah, and
shows the title and artwork on an Echo Show. The skill only works on your own Amazon
account (development mode), and nothing has to be published.

## One-time setup (about 15 minutes)

1. Go to **developer.amazon.com/alexa/console/ask** and sign in with the **same Amazon
   account as your Echo**. Create a free developer profile if asked.
2. **Create Skill**: name it anything (e.g. the site name). Pick **English (UK)**,
   **Other / Custom**, hosting **Provision your own**, then **Start from scratch**.
3. **Interfaces** (left menu): turn on **Audio Player**. Click **Save Interfaces**.
4. **Interaction Model → JSON Editor**: while logged in to the site as admin, open
   `https://quran.akdev.uk/admin/alexa-model.json` (it downloads a file). Open the
   file, copy all of it, paste it over everything in the JSON Editor, then click
   **Save Model** and **Build Model**.
5. **Endpoint**: choose **HTTPS**. In *Default Region* put `https://quran.akdev.uk/alexa`
   and pick **"My development endpoint has a certificate from a trusted certificate
   authority"**. Click **Save Endpoints**.
6. At the top of the Endpoint page, copy **Your Skill ID** (`amzn1.ask.skill....`).
   On web-vm add these lines to `.env`, then run `docker compose up -d`:

       ALEXA_SKILL_ID=amzn1.ask.skill.xxxxxxxx
       ALEXA_INVOCATION=quran recitations

7. **Test** tab: switch *Skill testing* to **Development**. Type
   "ask quran recitations to play surah al kahf" to check it, then try it on your Echo.

## Notes

- **Changing the wake phrase**: set `ALEXA_INVOCATION` (two or more words, lower case), then
  download the model again (step 4) and rebuild. "quran recitations" is the default.
- **New reciters**: Alexa only knows the reciters that were in the library when you
  downloaded the model. After adding reciters, repeat step 4. Reciters tagged only in
  Arabic can't be asked for by name (surahs still work).
- **Cloudflare**: if Alexa says there was a problem with the skill's response, make sure
  Cloudflare isn't challenging requests to `/alexa` (Bot Fight Mode or a WAF rule).
- Every request is checked as coming from Amazon (signature, certificate, skill id and
  time), as Amazon requires.
