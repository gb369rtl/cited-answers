# PDF.js, vendored

pdfjs-dist 6.5.438 (Mozilla, Apache License 2.0: LICENSE here), from
https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-6.5.438.tgz, checked against the registry's
integrity `sha512-vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA==`.

Copied unchanged: `build/pdf.min.mjs`, `build/pdf.worker.min.mjs` and `standard_fonts/` (Foxit and Liberation fonts,
their licences beside them), so a PDF that names a standard font without embedding it still renders.

Left out: `cmaps/` (character maps for some Chinese, Japanese and Korean PDFs) and `wasm/` (decoders for JPEG 2000
images and colour profiles, which would need `'wasm-unsafe-eval'` in the Content-Security-Policy). Such a PDF's page
may render without some text or images; the quote check itself works on the text pypdf extracted, on the server.

The app serves these files itself (static/pdfjs/), so pages load no script from another site. Update by replacing the
files with those of a newer release and changing the version and integrity above.
