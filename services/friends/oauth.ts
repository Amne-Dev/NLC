import { createRemoteJWKSet, jwtVerify } from "jose";

export interface ProviderConfig {
  MS_ID?: string;
  MS_SECRET?: string;
  ELY_ID?: string;
  ELY_SECRET?: string;
}
const ms = "https://login.microsoftonline.com/consumers/oauth2/v2.0/";
const keys = createRemoteJWKSet(
  new URL("https://login.microsoftonline.com/consumers/discovery/v2.0/keys"),
);
const ely = "https://account.ely.by/";
function config(env: ProviderConfig, p: string) {
  const id = p === "Microsoft" ? env.MS_ID : p === "Ely.by" ? env.ELY_ID : null;
  const secret = p === "Microsoft" ? env.MS_SECRET : env.ELY_SECRET;
  if (!id || !secret) throw new RangeError("This provider is not configured.");
  return { id, secret };
}
export function authorization(
  env: ProviderConfig,
  p: string,
  origin: string,
  state: string,
) {
  const { id } = config(env, p);
  const microsoft = p === "Microsoft";
  const url = new URL(microsoft ? ms + "authorize" : ely + "oauth2/v1");
  url.search = new URLSearchParams({
    client_id: id,
    redirect_uri: origin + "/callback",
    state,
    response_type: "code",
    scope: microsoft ? "openid profile" : "account_info",
    prompt: "consent",
    ...(microsoft ? { nonce: state } : {}),
  }).toString();
  return url.toString();
}
export async function verify(
  env: ProviderConfig,
  p: string,
  origin: string,
  state: string,
  code: string,
) {
  const { id, secret } = config(env, p);
  const microsoft = p === "Microsoft";
  const response = await fetch(
    microsoft ? ms + "token" : ely + "api/oauth2/v1/token",
    {
      method: "POST",
      body: new URLSearchParams({
        client_id: id,
        client_secret: secret,
        code,
        grant_type: "authorization_code",
        redirect_uri: origin + "/callback",
      }),
    },
  );
  if (!response.ok) throw new RangeError("Authorization failed.");
  const token = await response.json<{
    id_token: string;
    access_token: string;
  }>();
  if (microsoft) {
    const { payload } = await jwtVerify(token.id_token, keys, {
      audience: id,
      algorithms: ["RS256"],
      issuer:
        "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0",
    });
    if (payload.nonce !== state || !payload.sub)
      throw new RangeError("Invalid identity.");
    return payload.sub;
  }
  const profile = await fetch(ely + "api/account/v1/info", {
    headers: { Authorization: "Bearer " + token.access_token },
  });
  if (!profile.ok) throw new RangeError("Ely.by verification failed.");
  return (await profile.json<{ uuid: string }>()).uuid;
}
