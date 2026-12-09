import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

const PUBLIC_OAUTH_ENV = ['VITE_GOOGLE_CLIENT_ID', 'VITE_DISCORD_CLIENT_ID', 'VITE_DISCORD_REDIRECT_URI'];

// En desarrollo el servidor de Vite hace proxy de /api al servidor de Python
// (server.py, puerto 8000). En produccion server.py sirve ./dist y /api/search.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), PUBLIC_OAUTH_ENV);
  return {
    plugins: [react()],
    envPrefix: [],
    define: Object.fromEntries(PUBLIC_OAUTH_ENV.map(key => [
      `import.meta.env.${key}`,
      JSON.stringify(env[key] ?? '')
    ])),
    build: {
      reportCompressedSize: false,
      sourcemap: false,
      rollupOptions: {
        input: {
          main: 'index.html',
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
