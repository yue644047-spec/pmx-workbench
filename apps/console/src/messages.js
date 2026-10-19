// 把服务端的错误码翻成用户能懂的一句话。
// 界面不该把 COMMON.BUSINESS_RULE / QG2 / allow_unlocked 这类内部词汇甩给用户——
// 那是给开发者看的，不是给用的人看的。
const MESSAGES = {
  "COMMON.BUSINESS_RULE": "这一步现在做不了",
  "API.AUTH_DENIED": "你没有这个操作的权限",
  "API.ENDPOINT_NOT_REGISTERED": "这个功能还没开放",
  "API.UNAUTHENTICATED": "登录已过期，请重新登录",
  "GOV.GATE_NOT_RELEASED": "前置检查还没通过",
};

export function friendlyError(error) {
  if (!error) return "出了点问题";
  const text = String(error);
  const match = text.match(/^([A-Z][A-Z0-9_.]+)：?/);
  if (!match) return text;
  const code = match[1];
  const rest = text.slice(match[0].length).trim();
  const human = MESSAGES[code] || "这一步现在做不了";
  return rest ? `${human}：${rest}` : human;
}

export function friendlyDetail(detail) {
  if (!detail) return "";
  return String(detail)
    .replace(/COMMON\.BUSINESS_RULE：?/g, "")
    .replace(/\bQG2\b/g, "数据锁库检查")
    .replace(/allow_unlocked/g, "查看未锁库版本的开关")
    .replace(/allow_ocr/g, "OCR 开关")
    .trim();
}
