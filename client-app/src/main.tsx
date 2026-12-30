import "@fontsource-variable/geist";
import { useEffect } from "react";
import { createRoot } from "react-dom/client";
import { AuthProvider, useAuth } from "react-oidc-context";
import { SignedOut } from "./SignedOut";
import "./styles.css";
import { Workspace } from "./Workspace";

function App() {
  const auth = useAuth();
  const idle = !auth.isAuthenticated && !auth.isLoading && !auth.activeNavigator;

  // Nobody is signed in: go straight to the login form. After a failure, wait for a click, so
  // a broken setup cannot send the browser round in circles.
  useEffect(() => {
    if (idle && !auth.error) auth.signinRedirect();
  }, [idle, auth.error]);

  if (auth.isAuthenticated) return <Workspace />;
  return (
    <SignedOut>
      {auth.error ? (
        <>
          <h1>Sign-in did not work</h1>
          <p className="error" role="alert">{auth.error.message}</p>
          <button className="primary" onClick={() => auth.signinRedirect()}>
            Try again
          </button>
        </>
      ) : (
        <p className="quiet">Opening sign-in…</p>
      )}
    </SignedOut>
  );
}

// Authorization code flow with PKCE. Tokens stay in this tab's session storage and are
// renewed in the background.
const config = await (await fetch("/config.json")).json();
createRoot(document.getElementById("root")!).render(
  <AuthProvider
    {...config}
    scope="openid profile"
    redirect_uri={window.location.origin}
    post_logout_redirect_uri={window.location.origin}
    onSigninCallback={() => window.history.replaceState({}, "", "/")}
  >
    <App />
  </AuthProvider>,
);
