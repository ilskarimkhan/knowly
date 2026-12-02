import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { openBrowser, renderStill, selectComposition } from '@remotion/renderer';

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ttf': 'font/ttf',
  '.otf': 'font/otf',
  '.mp4': 'video/mp4',
  '.webm': 'video/webm',
  '.wav': 'audio/wav',
  '.mp3': 'audio/mpeg',
};

function startStaticServer(rootDir) {
  const resolvedRoot = path.resolve(rootDir);
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      try {
        const reqPath = decodeURIComponent((req.url || '/').split('?')[0]);
        const safeRel = reqPath === '/' ? 'index.html' : reqPath.replace(/^\/+/, '');
        let filePath = path.resolve(resolvedRoot, safeRel);
        if (!filePath.startsWith(resolvedRoot)) {
          res.writeHead(403);
          res.end('Forbidden');
          return;
        }
        if (fs.existsSync(filePath) && fs.statSync(filePath).isDirectory()) {
          filePath = path.join(filePath, 'index.html');
        }
        if (!fs.existsSync(filePath)) {
          res.writeHead(404);
          res.end('Not found');
          return;
        }
        const stat = fs.statSync(filePath);
        const ext = path.extname(filePath).toLowerCase();
        const contentType = MIME_TYPES[ext] || 'application/octet-stream';
        const range = req.headers.range;
        if (range) {
          const match = /^bytes=(\d*)-(\d*)$/.exec(range);
          if (match) {
            const start = match[1] ? Number(match[1]) : 0;
            const end = match[2] ? Math.min(Number(match[2]), stat.size - 1) : stat.size - 1;
            const chunkSize = end - start + 1;
            res.writeHead(206, {
              'Content-Range': `bytes ${start}-${end}/${stat.size}`,
              'Accept-Ranges': 'bytes',
              'Content-Length': chunkSize,
              'Content-Type': contentType,
            });
            fs.createReadStream(filePath, { start, end }).pipe(res);
            return;
          }
        }
        res.writeHead(200, {
          'Content-Length': stat.size,
          'Accept-Ranges': 'bytes',
          'Content-Type': contentType,
        });
        fs.createReadStream(filePath).pipe(res);
      } catch (err) {
        res.writeHead(500);
        res.end(String(err));
      }
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, url: `http://127.0.0.1:${addr.port}/` });
    });
  });
}

async function main() {
  const t0 = Date.now();
  const jobJsonPath = process.argv[2];
  if (!jobJsonPath || !fs.existsSync(jobJsonPath)) {
    throw new Error(`Missing batch stills job JSON: ${jobJsonPath}`);
  }
  const spec = JSON.parse(fs.readFileSync(jobJsonPath, 'utf-8'));
  const rawServeUrl = String(spec.serveUrl || '');
  const compositionId = String(spec.compositionId || 'BespokeLaunch');
  const frames = Array.isArray(spec.frames) ? spec.frames : [];
  if (!rawServeUrl || frames.length === 0) {
    throw new Error('batch_stills.mjs requires serveUrl and non-empty frames array');
  }

  let serverHandle = null;
  let serveUrl = rawServeUrl;
  if (!/^https?:\/\//i.test(rawServeUrl)) {
    serverHandle = await startStaticServer(rawServeUrl);
    serveUrl = serverHandle.url;
  }

  const browser = await openBrowser('chrome');
  try {
    const composition = await selectComposition({
      serveUrl,
      id: compositionId,
      puppeteerInstance: browser,
    });

    for (const item of frames) {
      await renderStill({
        composition,
        serveUrl,
        frame: Number(item.frame),
        output: String(item.output),
        puppeteerInstance: browser,
      });
    }
    const elapsedMs = Date.now() - t0;
    console.log(
      `batch_stills.mjs rendered ${frames.length} stills in ${elapsedMs}ms (${serveUrl})`
    );
  } finally {
    await browser.close({ silent: true });
    if (serverHandle && serverHandle.server) {
      await new Promise((resolve) => serverHandle.server.close(() => resolve()));
    }
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
