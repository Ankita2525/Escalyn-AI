// Dev-auth session. sessionStorage is readable by any script on the page, which is acceptable
// only for the local demo; Clerk mode will use Clerk's own session handling.
const TOKEN = "escalyn.token";
const TENANT = "escalyn.tenant";

export const session = {
  token: () => sessionStorage.getItem(TOKEN),
  tenantId: () => sessionStorage.getItem(TENANT),
  setToken: (value: string) => sessionStorage.setItem(TOKEN, value),
  setTenant: (value: string) => sessionStorage.setItem(TENANT, value),
  clear: () => {
    sessionStorage.removeItem(TOKEN);
    sessionStorage.removeItem(TENANT);
  },
};
