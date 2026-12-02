# weregrettoinform.you

Creatively processing rejection through computationally driven conceptual writing practices

## overview

Rejection is a normal part of life, particularly for artists. While most applications (for a fellowship, grant, job, etc.) are met with a denial, it is exhausting to receive a constant stream of "no's."

I've spent a lot of time this fall submitting applications. The torrent of rejections that followed drove me to look for a creative outlet to process this experience. At the same time, I couldn't help but notice a recurring pattern in these often polite, but ultimately impersonal, denial emails I was receiving. How many of them were even written by an actual person? Why am I spending so much time reading them? This is clearly a job for a computer.

Over the last decade I have been teaching myself natural language processing (primarily via the Python project [NLTK](https://www.nltk.org/)) in order to work with language as a structurally significant material in my instruction-based performance work (my training is in music composition so I use the term "scores" here). This exploration has led to a growing body of tools for a series of operas as well as images and arrangements of text inspired by conceptual writing practices. weregrettoinform.you is an opportunity to channel the energy of "no's" into something creative that simultaneously supports prototyping new methods for processing / transforming language.

The software keeps the shape of the original email and leaves words it identifies as negative visible. The surrounding text disappears or is covered with black boxes, with optional overlays that reveal punctuation or render selected nouns, adjectives, verbs, and adverbs as distinct gray boxes.

## setup

Install the project and its required NLTK data and browser:

```
uv sync
uv run python -m nltk.downloader punkt_tab stopwords vader_lexicon averaged_perceptron_tagger_eng
uv run playwright install chromium
```

## pipeline

The software currently:

1. ingests rejection emails (manually) exported as `.eml` files
2. extracts the email body from HTML
3. detects a loose structure: salutation, body, valediction
4. uses NLTK's VADER lexicon to detect negative words, which remain visible in the body text
5. uses the previous analysis to transform the remaining text in runs: each run is either rendered invisible or covered with a black box
6. optionally overlays selected punctuation and parts of speech: symbols appear as black text on white; nouns, adjectives, verbs, and adverbs appear as distinct gray boxes
7. renders local post and story format images intended to be shared on Instagram as PNGs after browser approval

Negative-word preservation uses NLTK's VADER lexicon as a lexical data source. It does not use VADER's `polarity_scores()` sentiment classification.

## structure

The salutation is treated as the project's structural anchor. A paragraph containing a greeting word and (my) name denotes the beginning of the rejection. The name is then treated as private text and "redacted" (blocked out).

The primary focus of this project is transforming/processing the body text, obscuring private information, and maintaining the overall structure of an email/letter. It is important that the overall shape of the message is preserved without exposing or calling out an organization or person.

The body text is handled in runs rather than word by word. The base transform randomly assigns each run to one of two states: invisible or covered with a black box. A percentage controls the proportion between the two: 0% renders all eligible body runs invisible, 100% renders them all blocked, and 50% renders a roughly equal balance. Negative words and paragraph breaks act as boundaries. Each render is random and expects a user to regenerate, approve, or end the session via a browser-based GUI; several approved variants can be made in one session.

The valediction is the most unstable part of this structure. Some rejections have them, some don't, and the variety of forms they take is extreme. Nonetheless, the software searches for a sign-off of some sort (ex: "Best, [NAME]") to denote the end of the rejection.

When a sign-off phrase is found it is treated as sufficient evidence of a valediction: the sign-off phrase and its punctuation are preserved and everything after it is blocked. An identifying name or organization can add confidence, but is not required. If no sign-off phrase is found, the uncertain valediction remains blocked.

## commands

List available source emails:

```
uv run weregrettoinform --list
```

Render one email:

```
uv run weregrettoinform --email <filename>
uv run weregrettoinform --email <filename> --include symbol --include noun
```

`<filename>` can be the full source filename or enough of it to identify one email. `--include` is repeatable and accepts `symbol`, `noun`, `adjective`, `verb`, and `adverb`. All sliders start at 50%; proportions are adjusted in the browser. The base slider is labeled `Blocked`.

The browser page opens with the first render. `Regenerate` creates a new random version using the current slider values. `Approve` exports exactly what is shown, and `Done` ends the session without exporting; earlier approvals are preserved. Approving the same render twice is skipped. The HTML contains the original text and remains local only to preserve privacy; approved PNGs are meant to be shared.

## outputs

Approved PNGs are written to `output/`. The private HTML used to produce each PNG remains local. Filenames include the blocked and overlay percentages, for example: `email-blocked21-symbol50-noun20-post-<timestamp>-<hash>.png`. `data/processed/image-manifest.json` records the mapping and deduplicates identical renders. Manually setting `"selected": true` on a manifest entry marks the final pick in `output/INDEX.md`.

## example

Blocked: 50%, symbol: 23%, noun: 29%
![Rejection email composition with punctuation and gray noun overlays, post format](assets/email-symbol-noun-post-example.png)
