// 请求身份的唯一边界。
//
// 为什么不在这里塞 X-User-Id：那是「自报身份」，VAL/PROD 下会被 401（见 P0-2）。
// 真正的身份由 auth.js 的 fetch 封装注入——有令牌就带 Authorization，
// 并且会主动删掉调用方误加的 X-User-Id。
//
// 保留这个函数而不是让各处直接写 `{}`：将来要加请求头（语言、客户端版本、
// 幂等键）只改这一处，不必再翻 12 个视图。
export function authHeaders(extra = {}) {
  return { ...extra };
}
