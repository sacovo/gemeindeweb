three.js 0.187.0, MIT licence (see LICENSE). Only the parts that the 3D view uses, in one file.

Made from the npm package, whose checksum was compared with the registry, without changes to the code:

    tar xzf three-0.187.0.tgz
    npx esbuild@0.25.0 entry.js --bundle --format=esm --minify --legal-comments=inline --outfile=three.view3d.min.js

`entry.js` names the parts. It is loaded only after a visitor asks for the 3D view, and by the start page "Tal".
