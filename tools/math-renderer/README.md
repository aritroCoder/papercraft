# Offline equation bundle

Papercraft uses MathJax's static TeX/SVG implementation inside MiniRacer's isolated
V8 context. Qt paints the resulting standalone SVG. This is not a browser or a
webview. There are no host callbacks, network loaders, or filesystem bindings.

`src/papercraft/assets/mathjax.js` is checked in so app builds need only Python.
To regenerate it from the pinned dependency lockfile, with Node and npm installed:

```sh
npm ci --prefix tools/math-renderer --ignore-scripts
npm run --prefix tools/math-renderer build
```

MathJax 3's static font bundle avoids the asynchronous font/network loading used
by newer component distributions. The entry point explicitly enables the math
packages used for research notation; it does not enable HTML, external images,
`require`, or autoload extensions. It also normalizes equation-label tables and
inlines the SVG table rules that normally live in MathJax's browser stylesheet.

The Python wrapper bounds equation size, V8 execution time and memory, validates
standalone SVG, and caches successful and failed conversions. Every desktop CI
job tests research equations and smoke-tests the frozen engine, ICU data, and
font paths. MathJax's Apache-2.0 license is in `packaging/licenses/`.
