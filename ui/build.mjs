import fs from 'node:fs';
import path from 'node:path';
import esbuild from 'esbuild';

const root = path.resolve(import.meta.dirname);
const distDir = path.join(root, 'dist');
fs.mkdirSync(distDir, { recursive: true });

const built = await esbuild.build({
  entryPoints: [path.join(root, 'src', 'app.ts')],
  bundle: true,
  format: 'esm',
  minify: true,
  write: false,
  target: ['es2020'],
});

const js = built.outputFiles[0].text;
const css = fs.readFileSync(path.join(root, 'src', 'styles.css'), 'utf8');
const template = fs.readFileSync(path.join(root, 'src', 'index.html'), 'utf8');

const html = template
  .replace('/*__INLINE_CSS__*/', () => css)
  .replace('/*__INLINE_JS__*/', () => js.replace(/<\/script>/gi, '<\\/script>'));

const outPath = path.join(distDir, 'app.html');
fs.writeFileSync(outPath, html, 'utf8');
console.log(`Built ${outPath} (${Buffer.byteLength(html, 'utf8')} bytes)`);
