# Paperlamp

Paste an arXiv link and get short, narrated, animated videos that explain the paper. It runs on your own computer.

Every paper gets two sets:

- **Big picture:** the problem, how the method works and what the authors found.
- **Deep maths:** definitions, assumptions, key equations, and proofs or derivations worked through line by line.

To set it up, follow [SETUP.md](SETUP.md).

## Sample

Click a picture to open the video. Both explain the same paper, [HalluPrism](https://arxiv.org/abs/2608.29193).

| Big picture | Deep maths |
| --- | --- |
| [![Big picture sample](samples/halluprism/video-1/poster.jpg)](samples/halluprism/video-1/video.mp4) | [![Deep maths sample](samples/halluprism/video-4/poster.jpg)](samples/halluprism/video-4/video.mp4) |

## How it works

1. It asks arXiv for the paper once, and reads the web version. If there isn't one, it reads the PDF.
2. A language model (Google's Gemini by default) picks the ideas and fills in a form for each scene: which kind of picture, which words, which equation.
3. Paperlamp checks the form against the paper, and sends mistakes back to be fixed, at most twice.
4. A voice on your computer reads the narration, and Paperlamp's own code draws the video.

## Why the AI never writes code

Some tools let a model write animation code and then run it. That means running code nobody has read, written by a model that has just read a stranger's document. Here the model can only fill in a form. Thirteen kinds of picture are drawn by code that ships with the app, so a bad answer gives a bad picture at worst.

The drawing still runs in a separate, locked process. It has no internet, can't open your files or your key, can't start other programs, and has limits on time and memory. `./paperlamp check` tries to break out of that lock and tells you if anything gets through.

## What is checked, and what isn't

| Checked by the app | How |
| --- | --- |
| Quotes given as sources | matched to the paper's text |
| Numbers that are said or drawn | found in the paper, or worked out again from its numbers |
| Equations given as the paper's | compared with the paper's own LaTeX, symbol by symbol |
| Steps the AI adds to a derivation | marked with a +, and tested at 400 random points where that is possible |

A numerical test can catch a wrong step, but it isn't a proof. Steps that couldn't be tested say "not checked".

Nothing here can tell whether an explanation in words is right. A model can quote the paper correctly and still explain it badly. Each picture shows the section, equation or page it comes from, so open the paper there before you rely on it.

When a paper only has a PDF, its equations can't be compared automatically, and the app tells you to compare them by eye.

## Privacy

- Your key is kept in `~/.config/paperlamp`, in a file only your user can read. It is sent to Google and nowhere else. It never reaches the page, the logs or this folder.
- The page is served only to your own computer.
- With a free Google key, Google may use what you send to improve its products, and people may read it. That is fine for papers already on arXiv. Don't use it for anything unpublished or private.
- With a local model (Ollama), nothing leaves your computer except the request to arXiv.

## arXiv

Paperlamp reads one paper at a time, waits between requests as arXiv asks, and fetches each paper once. The papers belong to their authors, and most licences don't let you republish them. Keep the videos for your own study unless the paper's licence allows more.

## Settings

Copy any of these into a file called `settings.json` in this folder:

```json
{
  "big": 3,
  "deep": 3,
  "audience": "a physics student who knows Gaussian processes",
  "voice": "auto",
  "kokoro_voice": "af_heart",
  "height": 720,
  "captions": true,
  "provider": "gemini",
  "gemini_models": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
}
```

- **Audience:** say what you already know, and the explanations start from there. This line is sent to the model.
- **Another model service:** set `"provider": "openai"` with `"openai_url"` and `"openai_model"`, for any service with an OpenAI-style address. Its key goes in `~/.config/paperlamp/openai.key`.
- **A local model:** install Ollama, run `ollama pull qwen3:14b`, and set `"provider": "ollama"`. It needs about 10 GB of memory. Expect more mistakes and more videos left out than with Gemini.

## Tests

`./paperlamp test` runs them all. They use a small invented paper and recorded answers, so they need no key and no internet.

## Credits

Built with the help of Claude. The scenes of the HalluPrism sample were written by Claude, by hand, and not by Gemini.

The sample explains [HalluPrism: When Multimodal Uncertainty Should Diagnose, Not Decide](https://arxiv.org/abs/2608.29193) by Aman Prakash, Sourish Dasgupta and Tanmoy Chakraborty, which is under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) licence. The videos are an adaptation, and the authors haven't reviewed or endorsed them.

Inside: skia-python (drawing), ziamath with the STIX Two Math font (equations), PyAV (video), Flite (basic voice), Kokoro (natural voice), Flask, and the fonts Bricolage Grotesque and Atkinson Hyperlegible. Font and voice licences are beside their files in `src/paperlamp`.
