import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AUTH_CONFIG, loadAuthConfig } from './authConfig';

/**
 * Sesión de Kinora basada en proveedores externos.
 *
 * - Google: Google Identity Services (token OAuth) + endpoint userinfo.
 * - Discord: OAuth2 con código + PKCE en una ventana emergente; el servidor
 *   canjea el código, así el access token nunca pasa por el navegador.
 *
 * El token del proveedor se envía una sola vez a `/api/session`: el servidor
 * lo valida, crea/actualiza el perfil y responde con una cookie HttpOnly
 * firmada. Esa cookie es la identidad real para comentar; el navegador solo
 * guarda una copia del perfil para pintar la interfaz.
 */

const SESSION_KEY = 'kinora:auth-session';
const DISCORD_STATE_KEY = 'kinora:discord-oauth-state';
// A dónde volver tras el login (el enlace de un evento o una sala compartida)
// y el verificador PKCE, para que la pestaña del callback pueda terminar el
// flujo sola cuando el navegador no le pasa `window.opener` (Opera, popups
// abiertos como pestaña, etc.).
const RETURN_KEY = 'kinora:return-to';
const pkceKey = state => `kinora:discord-pkce:${state}`;
const GOOGLE_SCRIPT = 'https://accounts.google.com/gsi/client';
const DISCORD_ISSUER = 'https://discord.com';

const AuthContext = createContext({
  user: null,
  provider: null,
  busy: null,
  signInWithGoogle: async () => {},
  signInWithDiscord: async () => {},
  signOut: () => {}
});

/** Abre el inicio de sesión; `then` se ejecuta si la persona entra con su cuenta. */
export const requestLogin = (reason, then) =>
  window.dispatchEvent(new CustomEvent('kinora:login', { detail: { reason, then } }));

const makeError = (code, extra = {}) => {
  const error = new Error(code);
  error.code = code;
  Object.assign(error, extra);
  return error;
};

function cacheableSession(session) {
  return {
    v: session.v,
    provider: session.provider,
    createdAt: session.createdAt,
    user: {
      id: session.user.id,
      name: session.user.name,
      avatar: session.user.avatar,
      username: session.user.username,
      provider: session.user.provider
    }
  };
}

const readStoredSession = () => {
  try {
    if (typeof window === 'undefined') return null;
    const raw = window.localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.provider || !parsed.user || !parsed.user.name) return null;
    return cacheableSession(parsed);
  } catch {
    return null;
  }
};

const persistSession = session => {
  try {
    if (session) window.localStorage.setItem(SESSION_KEY, JSON.stringify(cacheableSession(session)));
    else window.localStorage.removeItem(SESSION_KEY);
  } catch {
    /* almacenamiento bloqueado: la sesión vive en memoria */
  }
};

const rememberReturn = () => {
  try {
    window.localStorage.setItem(
      RETURN_KEY,
      JSON.stringify({ p: window.location.pathname + window.location.search, t: Date.now() })
    );
  } catch {
    /* almacenamiento bloqueado */
  }
};

/** Vuelve al enlace original (evento/sala) cuando el login fue en otra página. */
const applyReturn = () => {
  let target = '';
  try {
    const raw = JSON.parse(window.localStorage.getItem(RETURN_KEY) || 'null');
    window.localStorage.removeItem(RETURN_KEY);
    // Un intento de login abandonado no debe arrastrar el enlace para siempre.
    if (raw && typeof raw.p === 'string' && Date.now() - Number(raw.t || 0) < 15 * 60 * 1000) target = raw.p;
  } catch {
    target = '';
  }
  const here = window.location.pathname + window.location.search;
  if (!target || target === here || !target.startsWith('/') || target.startsWith('//')) return false;
  window.location.assign(target);
  return true;
};

const randomState = () => {
  const bytes = new Uint8Array(24);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
};

let googleScriptPromise = null;

const loadGoogleIdentity = () => {
  if (typeof window === 'undefined') return Promise.reject(makeError('unavailable'));
  if (window.google?.accounts?.oauth2) return Promise.resolve(window.google);
  if (googleScriptPromise) return googleScriptPromise;

  googleScriptPromise = new Promise((resolve, reject) => {
    const fail = () => {
      googleScriptPromise = null;
      // Permite reintentar: un <script> que ya falló no vuelve a emitir load.
      document.querySelector('script[data-kinora-google-identity]')?.remove();
      reject(makeError('google_unavailable'));
    };
    const done = () => {
      if (window.google?.accounts?.oauth2) resolve(window.google);
      else fail();
    };

    const existing = document.querySelector('script[data-kinora-google-identity]');
    if (existing) {
      existing.addEventListener('load', done, { once: true });
      existing.addEventListener('error', fail, { once: true });
      return;
    }

    const script = document.createElement('script');
    script.src = GOOGLE_SCRIPT;
    script.async = true;
    script.defer = true;
    script.dataset.kinoraGoogleIdentity = 'true';
    script.addEventListener('load', done, { once: true });
    script.addEventListener('error', fail, { once: true });
    document.head.appendChild(script);
  });

  return googleScriptPromise;
};

/**
 * Carga el script de Google antes de pulsar el botón. Al abrir la ventana de
 * login ya se descarga; así `requestAccessToken` se ejecuta dentro del gesto
 * del usuario y el navegador no bloquea la ventana emergente por la espera.
 */
export const preloadGoogleIdentity = () => {
  if (window.kinoraDesktop?.signIn || !AUTH_CONFIG.googleClientId) return Promise.resolve(null);
  return loadGoogleIdentity().catch(() => null);
};

const createServerSession = async (provider, accessToken, extra = {}) => {
  const response = await fetch('/api/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ provider, token: accessToken, ...extra }),
    credentials: 'same-origin',
    cache: 'no-store'
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok || !data?.ok || !data.user) {
    throw makeError('session_failed', { status: response.status, error: data?.error });
  }
  return data.user;
};

export function AuthProvider({ children }) {
  const [session, setSession] = useState(readStoredSession);
  const [busy, setBusy] = useState(null);
  const touchedRef = useRef(false);

  useEffect(() => {
    persistSession(session);
  }, [session]);

  const commit = useCallback(profile => {
    touchedRef.current = true;
    const next = {
      v: 1,
      provider: profile.provider,
      user: profile.user,
      createdAt: Date.now()
    };
    setSession(next);
    return next;
  }, []);

  // La cookie del servidor manda: al cargar se recupera el perfil real y se
  // descarta cualquier copia local de una sesión que ya expiró.
  useEffect(() => {
    let alive = true;
    fetch('/api/session', { cache: 'no-store', credentials: 'same-origin' })
      .then(async response => {
        if (!alive || touchedRef.current) return;
        if (response.status === 401) {
          setSession(null);
          return;
        }
        const data = await response.json().catch(() => null);
        if (!alive || touchedRef.current || !data?.ok || !data.user) return;
        commit({ provider: data.user.provider || 'google', user: data.user });
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [commit]);

  useEffect(() => {
    const desktop = window.kinoraDesktop;
    if (!desktop?.onChanged) return undefined;
    let active = true;
    let revision = 0;
    const refresh = async () => {
      const current = ++revision;
      try {
        const response = await fetch('/api/session', { cache: 'no-store', credentials: 'same-origin' });
        const data = response.ok ? await response.json() : null;
        if (!active || current !== revision) return;
        if (data?.ok && data.user) {
          commit({ provider: data.user.provider, user: data.user });
        } else if (response.status === 401) {
          touchedRef.current = true;
          setSession(null);
        }
      } catch {
        /* keep the current account on transient connection errors */
      }
    };
    const restore = event => { if (event.persisted) refresh(); };
    const unsubscribe = desktop.onChanged(refresh);
    window.addEventListener('pageshow', restore);
    return () => {
      active = false;
      unsubscribe();
      window.removeEventListener('pageshow', restore);
    };
  }, [commit]);

  // Al guardar el perfil o el apodo, el botón de cuenta se actualiza al instante.
  useEffect(() => {
    const refresh = () => {
      fetch('/api/session', { cache: 'no-store', credentials: 'same-origin' })
        .then(response => (response.ok ? response.json() : null))
        .then(data => {
          if (!data?.ok || !data.user) return;
          setSession(current =>
            current ? { ...current, user: { ...current.user, ...data.user } } : current
          );
        })
        .catch(() => {});
    };
    window.addEventListener('kinora:identity-changed', refresh);
    return () => window.removeEventListener('kinora:identity-changed', refresh);
  }, []);

  const signInDesktop = useCallback(async provider => {
    setBusy(provider);
    try {
      const result = await window.kinoraDesktop.signIn(provider);
      if (!result?.user) throw makeError(result?.error || 'session_failed');
      return commit({ provider: result.user.provider || provider, user: result.user });
    } finally {
      setBusy(null);
    }
  }, [commit]);

  const signInWithGoogle = useCallback(async () => {
    if (window.kinoraDesktop?.signIn) return signInDesktop('google');
    if (!AUTH_CONFIG.googleClientId) throw makeError('missing_config', { provider: 'google' });
    rememberReturn();
    setBusy('google');
    try {
      const google = await loadGoogleIdentity();
      const profile = await new Promise((resolve, reject) => {
        let settled = false;
        const finish = (error, value) => {
          if (settled) return;
          settled = true;
          if (error) reject(error);
          else resolve(value);
        };

        const client = google.accounts.oauth2.initTokenClient({
          client_id: AUTH_CONFIG.googleClientId,
          scope: 'openid email profile',
          callback: async response => {
            if (!response || response.error) {
              finish(makeError('cancelled'));
              return;
            }
            try {
              const user = await createServerSession('google', response.access_token);
              finish(null, user);
            } catch (error) {
              finish(error?.code ? error : makeError('profile_failed'));
            }
          },
          error_callback: error => {
            const type = error?.type || '';
            if (type === 'popup_closed') finish(makeError('cancelled'));
            else if (type === 'popup_failed_to_open') finish(makeError('popup_blocked'));
            else finish(makeError('oauth_failed'));
          }
        });

        try {
          client.requestAccessToken({ prompt: 'select_account' });
        } catch (error) {
          finish(makeError('popup_blocked', { cause: error }));
        }
      });

      const next = await commit({ provider: 'google', user: profile });
      applyReturn();
      return next;
    } finally {
      setBusy(null);
    }
  }, [commit, signInDesktop]);

  const signInWithDiscord = useCallback(async () => {
    if (window.kinoraDesktop?.signIn) return signInDesktop('discord');
    if (!AUTH_CONFIG.discordClientId) await loadAuthConfig();
    if (!AUTH_CONFIG.discordClientId) throw makeError('missing_config', { provider: 'discord' });
    rememberReturn();
    setBusy('discord');

    try {
      const state = randomState();
      try {
        window.sessionStorage.setItem(DISCORD_STATE_KEY, state);
      } catch {
        /* almacenamiento bloqueado: el state sigue en memoria */
      }

      const verifier = randomState() + randomState();
      try {
        window.localStorage.setItem(pkceKey(state), verifier);
      } catch {
        /* almacenamiento bloqueado: solo funcionará con `window.opener` */
      }
      const digest = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
      const challenge = btoa(String.fromCharCode(...new Uint8Array(digest)))
        .replace(/\+/g, '-')
        .replace(/\//g, '_')
        .replace(/=+$/, '');

      const params = new URLSearchParams({
        client_id: AUTH_CONFIG.discordClientId,
        response_type: 'code',
        scope: 'identify',
        state,
        redirect_uri: AUTH_CONFIG.discordRedirectUri,
        code_challenge: challenge,
        code_challenge_method: 'S256'
      });

      const authUrl = `https://discord.com/oauth2/authorize?${params.toString()}`;
      const popup = window.open(
        authUrl,
        'kinora-discord-login',
        'popup=yes,width=520,height=760,menubar=no,toolbar=no,location=yes,status=no'
      );

      // Sin ventana emergente (bloqueada o rota, como en Opera móvil) el login
      // sigue en esta pestaña: la página del callback canjea el código con el
      // verificador que quedó en localStorage y vuelve al enlace invitado.
      if (!popup) {
        window.location.assign(authUrl);
        return undefined;
      }

      const user = await new Promise((resolve, reject) => {
        let settled = false;
        let received = false;

        const storedState = (() => {
          try {
            return window.sessionStorage.getItem(DISCORD_STATE_KEY) || state;
          } catch {
            return state;
          }
        })();

        const clear = () => {
          window.removeEventListener('message', onMessage);
          window.clearInterval(closedPoll);
          window.clearTimeout(timeout);
          try {
            window.sessionStorage.removeItem(DISCORD_STATE_KEY);
          } catch {
            /* ignore */
          }
        };

        const finish = (error, value) => {
          if (settled) return;
          settled = true;
          clear();
          if (error) reject(error);
          else resolve(value);
        };

        async function onMessage(event) {
          if (event.origin !== window.location.origin) return;
          if (event.source !== popup) return;
          if (event.data?.type !== 'kinora:discord-oauth') return;

          received = true;
          const data = event.data;

          if (data.error) {
            finish(makeError(data.error === 'access_denied' ? 'cancelled' : 'oauth_failed'));
            return;
          }
          if (!data.code) {
            finish(makeError('oauth_failed'));
            return;
          }
          if (!data.state || data.state !== storedState) {
            finish(makeError('oauth_failed', { cause: 'state_mismatch' }));
            return;
          }
          if (data.iss && data.iss !== DISCORD_ISSUER) {
            finish(makeError('oauth_failed', { cause: 'issuer_mismatch' }));
            return;
          }

          try {
            const user = await createServerSession('discord', '', {
              code: data.code,
              verifier,
              redirect_uri: AUTH_CONFIG.discordRedirectUri
            });
            finish(null, user);
          } catch (error) {
            // Si el canje falló pero la pestaña del callback ya dejó la cookie
            // (flujo sin opener), la sesión existe igual: se recoge aquí.
            try {
              const res = await fetch('/api/session', { cache: 'no-store', credentials: 'same-origin' });
              const body = res.ok ? await res.json() : null;
              if (body?.ok && body.user) {
                finish(null, body.user);
                return;
              }
            } catch {
              /* sin red: se informa el error original */
            }
            finish(error?.code ? error : makeError('profile_failed'));
          }
        }

        window.addEventListener('message', onMessage);

        const closedPoll = window.setInterval(() => {
          if (!received && popup.closed) finish(makeError('cancelled'));
        }, 500);

        const timeout = window.setTimeout(() => finish(makeError('timeout')), 5 * 60 * 1000);
      });

      const next = await commit({ provider: 'discord', user });
      try {
        window.localStorage.removeItem(pkceKey(state));
      } catch {
        /* ignore */
      }
      applyReturn();
      return next;
    } finally {
      setBusy(null);
    }
  }, [commit, signInDesktop]);

  const signOut = useCallback(({ everywhere = false } = {}) => {
    touchedRef.current = true;
    fetch(everywhere ? '/api/session?all=1' : '/api/session', {
      method: 'DELETE',
      cache: 'no-store',
      keepalive: true,
      credentials: 'same-origin'
    }).catch(() => {});
    setSession(null);
    try {
      window.localStorage.removeItem(SESSION_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  const value = useMemo(
    () => ({
      user: session?.user ?? null,
      provider: session?.provider ?? null,
      busy,
      signInWithGoogle,
      signInWithDiscord,
      signOut
    }),
    [session, busy, signInWithGoogle, signInWithDiscord, signOut]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
