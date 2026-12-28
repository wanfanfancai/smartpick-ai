export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
  }
}

export async function api<T = unknown>(
  url: string,
  body?: unknown,
  method = "POST",
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(
    "/api/" + url,
    body == null
      ? { cache: "no-store", signal }
      : {
          method,
          signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    const message =
      typeof problem?.detail === "string"
        ? problem.detail
        : "请求失败，请检查输入或刷新重试";
    const requestId = response.headers.get("X-Request-ID");
    throw new ApiError(
      requestId && response.status >= 500
        ? message + " · 请求 " + requestId
        : message,
      response.status,
    );
  }
  return response.json();
}
