import type { ReactNode } from "react";

/**
 * Shown while nobody is signed in. Keycloak's login page uses the same markup
 * (identity/theme/template.ftl) and stylesheet, so signing in feels like one app.
 */
export function SignedOut({ children }: { children: ReactNode }) {
  return (
    <div className="signed-out">
      <main className="signin">
        <p className="brand">File agent</p>
        {children}
      </main>
    </div>
  );
}
