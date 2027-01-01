import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import oldTvCss from './scripts/old-tv-css.mjs';
import adsDemo from './scripts/ads-demo.mjs';
import brotliAssets from './scripts/brotli-assets.mjs';

const PUBLIC_OAUTH_ENV = ['VITE_GOOGLE_CLIENT_ID', 'VITE_DISCORD_CLIENT_ID', 'VITE_DISCORD_REDIRECT_URI'];

// El diccionario del idioma se pide aparte (src/i18n). Esta línea en index.html lo
// adelanta para que baje a la vez que la aplicación y no después de ella.
const preloadLocale = {
  name: 'kinora-preload-locale',
  transformIndexHtml: {
    order: 'post',
    handler(html, { bundle, filename }) {
      if (!bundle || !filename.replace(/\\/g, '/').endsWith('/index.html')) return html;
      const files = {};
      for (const chunk of Object.values(bundle)) {
        const match = /\/i18n\/locales\/(\w+)\.js$/.exec((chunk.facadeModuleId || '').replace(/\\/g, '/'));
        if (match) files[match[1]] = `/${chunk.fileName}`;
      }
      const script = `(function(f){var c='';try{c=localStorage.getItem('kinora_ui_locale')||''}catch(e){}`
        + `var l=c?[c]:(navigator.languages||[navigator.language]),k='en';`
        + `for(var i=0;i<l.length;i++){var b=String(l[i]||'').toLowerCase().split(/[-_]/)[0];if(f[b]){k=b;break}}`
        + `var p=document.createElement('link');p.rel='modulepreload';p.href=f[k];document.head.appendChild(p)})`
        + `(${JSON.stringify(files)})`;
      return { html, tags: [{ tag: 'script', children: script, injectTo: 'head' }] };
    }
  }
};

// Las rutas /embed/... de la web usan embed.html (reproductor para el iframe público).
const embedRoute = {
  name: 'kinora-embed-route',
  configureServer(server) {
    server.middlewares.use((req, _res, next) => {
      const [path, query] = String(req.url || '').split('?');
      if (path === '/embed' || path.startsWith('/embed/')) {
        req.url = '/embed.html' + (query ? `?${query}` : '');
      }
      next();
    });
  }
};

// En desarrollo el servidor de Vite hace proxy de /api al servidor de Python
// (server.py, puerto 8000). En produccion server.py sirve ./dist y /api/search.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), PUBLIC_OAUTH_ENV);
  return {
    plugins: [react(), preloadLocale, embedRoute, brotliAssets(), process.env.KINORA_ADS_DEMO === '1' && adsDemo()],
    envPrefix: [],
    define: Object.fromEntries(PUBLIC_OAUTH_ENV.map(key => [
      `import.meta.env.${key}`,
      JSON.stringify(env[key] ?? '')
    ])),
    css: { postcss: { plugins: [oldTvCss()] } },
    build: {
      // Lo habitual de Vite, pero con Chrome 79: es el navegador de los LG de 2021.
      // Sin esto la página ni arranca allí (`?.` y `??` son de Chrome 80).
      target: ['es2020', 'chrome79', 'edge88', 'firefox78', 'safari14'],
      reportCompressedSize: false,
      sourcemap: false,
      rollupOptions: {
        input: {
          main: 'index.html',
          embed: 'embed.html',
          desktop: 'auth/desktop.html',
          terms: 'terms.html',
          privacy: 'privacy.html'
        }
      }
    },
    server: {
      fs: {
        deny: [
          '.env', '.env.*', '*.{crt,pem,key,pfx}', '**/.git/**',
          '**/*.{db,sqlite,sqlite3}{,-wal,-shm}', '**/server.py', '**/streams/**', '**/data/tv-channels*.json'
        ]
      },
      proxy: {
        '/api': 'http://127.0.0.1:8000',
        '/_kinora/local-preview': 'http://127.0.0.1:8000'
      }
    }
  };
});
