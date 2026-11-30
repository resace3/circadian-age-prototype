# Third-party material

## Research content: Shim & Onnela (2026), CC BY 4.0

`circadian_age_studio/app/research.py` and `circadian_age_studio/app/paper_source_data.json` contain numbers
transcribed from:

> Jinjoo Shim & Jukka-Pekka Onnela, "Longitudinal digital phenotyping of activity rhythms and biological aging
> using commercial wearables", *Nature Communications* 17:10155 (2026).
> https://doi.org/10.1038/s41467-026-76147-6

The article, its Supplementary Information and its Source Data are published under the
[Creative Commons Attribution 4.0 International License](https://creativecommons.org/licenses/by/4.0/).
Changes made here: only a subset is included (Tables 2 and 3; Supplementary Tables 4, 5 and 7; Source Data
for Fig. 2 (mean profile), Fig. 3 (year-1 group means), Supplementary Fig. 4 (correlation matrix, rounded to
three decimals) and Supplementary Fig. 10), reformatted as Python/JSON. The paper's text is summarised, not
reproduced. The authors did not review or endorse this software.

## Bundled JavaScript libraries (`circadian_age_studio/app/static/vendor/`)

| File | Library | License | Text |
|---|---|---|---|
| `react.production.min.js`, `react-dom.production.min.js` | React 18.3.1 | MIT | [licenses/MIT-react.txt](licenses/MIT-react.txt) |
| `htm.umd.js` | htm 3.1.1 (developit/htm) | Apache License 2.0 | [licenses/Apache-2.0-htm.txt](licenses/Apache-2.0-htm.txt) |
| `plotly-cartesian.min.js` | plotly.js 2.35.2 (cartesian bundle) | MIT | [licenses/MIT-plotly.txt](licenses/MIT-plotly.txt) |

Python dependencies (NumPy, SciPy, FastAPI, uvicorn) are installed from PyPI when the image is built and are
not redistributed here.
