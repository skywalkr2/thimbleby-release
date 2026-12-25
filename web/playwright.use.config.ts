// The page the built app serves, used once: `deploy/desktop/build_support/use_check.py` runs this against the app it
// started, with the settings of the fresh-install test.
import install from "./playwright.install.config";

export default { ...install, testMatch: /use\.spec\.ts/ };
