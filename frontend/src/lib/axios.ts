import axios from 'axios';

/**
 * Resolves the backend API base URL.
 * Priority: NEXT_PUBLIC_API_URL env var → onrender.com hardcoded fallback → empty (localhost proxy)
 */
export const getBaseUrl = (): string => {
  // Server-side or build time: use env var
  const envUrl = process.env.NEXT_PUBLIC_API_URL;

  if (envUrl && envUrl.startsWith('http')) {
    return envUrl.replace(/\/+$/, '');
  }

  // Client-side: detect onrender.com deployment
  if (typeof window !== 'undefined') {
    if (window.location.hostname.includes('onrender.com')) {
      return 'https://greenxchange-backend-dy79.onrender.com';
    }
    // Local development — use relative URL (Next.js proxy or direct)
    if (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') {
      return 'http://localhost:8000';
    }
  }

  return 'https://greenxchange-backend-dy79.onrender.com';
};

const api = axios.create({
  baseURL: getBaseUrl(),
  timeout: 90000, // 90s for AI model inference and photo processing
  withCredentials: true, // required so the httpOnly refresh_token cookie is sent/stored cross-origin
  headers: {
    'Content-Type': 'application/json',
  },
});

// Inject stored access token into every request
api.interceptors.request.use(
  (config) => {
    if (typeof window !== 'undefined') {
      const token = localStorage.getItem('access_token');
      if (token) {
        config.headers['Authorization'] = `Bearer ${token}`;
      }
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Pages a signed-out visitor is allowed to be on; never bounce them to /login.
const PUBLIC_PATHS = ['/login', '/register', '/verify-email', '/reset-password', '/forgot-password', '/org', '/plants/public'];

// Several requests can hit 401 together when the access token expires.
// Share one refresh call between them instead of sending one each.
let refreshInFlight: Promise<string> | null = null;

function refreshAccessToken(): Promise<string> {
  if (!refreshInFlight) {
    refreshInFlight = axios
      .post(`${getBaseUrl()}/auth/refresh`, {}, { timeout: 10000, withCredentials: true })
      .then((res) => {
        const token: string = res.data.access_token;
        if (typeof window !== 'undefined') localStorage.setItem('access_token', token);
        api.defaults.headers.common['Authorization'] = `Bearer ${token}`;
        return token;
      })
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
}

// Auto-refresh on 401
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    const url: string = originalRequest?.url ?? '';

    // Login, registration and the refresh call itself must report their own 401s.
    const isAuthCall = url.includes('/auth/');

    if (error.response?.status === 401 && originalRequest && !originalRequest._retry && !isAuthCall) {
      originalRequest._retry = true;
      try {
        const token = await refreshAccessToken();
        originalRequest.headers['Authorization'] = `Bearer ${token}`;
        return api(originalRequest);
      } catch (refreshError: any) {
        // Only end the session when the server says the refresh is invalid.
        // A network error or slow server must not sign the user out.
        const status = refreshError?.response?.status;
        if ((status === 401 || status === 403) && typeof window !== 'undefined') {
          localStorage.removeItem('access_token');
          localStorage.removeItem('gx_user');
          const onPublicPage = PUBLIC_PATHS.some((p) => window.location.pathname.startsWith(p));
          if (!onPublicPage) window.location.href = '/login';
        }
        return Promise.reject(error);
      }
    }

    return Promise.reject(error);
  }
);

export default api;
