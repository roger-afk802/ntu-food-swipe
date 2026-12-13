// Supabase Google sign-in. The backend supplies the project URL and publishable key,
// so the browser always signs in to the same project the API verifies tokens against.
const auth = (() => {
  let client = null;

  async function loadLibrary() {
    if (window.supabase) return;
    await new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2";
      script.onload = resolve;
      script.onerror = () => reject(new Error("無法載入 Google 登入模組，請重新整理。"));
      document.head.append(script);
    });
  }

  async function init(apiBase) {
    const response = await fetch(apiBase + "/api/public-config", { cache: "no-store" });
    if (!response.ok) return false;
    const settings = (await response.json()).auth;
    if (!settings) return false;
    await loadLibrary();
    client = window.supabase.createClient(settings.supabase_url, settings.supabase_publishable_key, {
      auth: { flowType: "pkce", persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    });
    return true;
  }

  async function session() {
    if (!client) return null;
    const { data, error } = await client.auth.getSession();
    if (error) throw error;
    return data.session;
  }

  async function signIn() {
    if (!client) throw new Error("登入服務尚未設定。");
    const { error } = await client.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: location.origin + location.pathname },
    });
    if (error) throw error;
  }

  async function signOut() {
    if (client) await client.auth.signOut({ scope: "local" });
  }

  return { init, session, signIn, signOut };
})();
