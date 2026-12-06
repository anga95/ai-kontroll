export const paths = { native: { models: '/api/v1/models', chat: '/api/v1/chat' }, openai: { models: '/v1/models', chat: '/v1/chat/completions' } };
export function baseUrl(value) {
  let u; try { u = new URL(value.trim()); } catch { throw new Error('Ange en serveradress, till exempel http://127.0.0.1:1234.'); }
  const host = u.hostname.toLowerCase().replace(/^\[|\]$/g, '');
  const ip = host.split('.').map(Number);
  const localIP = /^\d+\.\d+\.\d+\.\d+$/.test(host) && ip.every(x => x >= 0 && x <= 255) && (ip[0] === 10 || ip[0] === 127 || (ip[0] === 192 && ip[1] === 168) || (ip[0] === 172 && ip[1] >= 16 && ip[1] <= 31));
  const localHost = host === 'localhost' || host.endsWith('.local') || host === '::1' || /^(fc|fd)[0-9a-f]{2}:/.test(host);
  if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password || (!localIP && !localHost)) throw new Error('Använd en lokal IP-adress, localhost eller ett .local-namn. Panelen är avsedd för ditt LAN.');
  if (u.search || u.hash || !['/', '/v1', '/v1/', '/api/v1', '/api/v1/'].includes(u.pathname)) throw new Error('Ange bara serveradressen och porten, utan en API-sökväg.');
  return u.origin;
}
export function parseModels(data, mode) {
  const rows = mode === 'native' ? data.models : data.data;
  if (!Array.isArray(rows)) throw new Error('API:t svarade, men modellistan har ett oväntat format. Kontrollera API-varianten.');
  return rows.filter(m => mode === 'native' ? m.type === 'llm' : m.type !== 'embedding' && !/embed/i.test(m.id || '')).map(m => ({
    id: mode === 'native' ? (m.loaded_instances?.[0]?.id || m.key) : m.id,
    key: m.key || m.id,
    name: m.display_name || m.id || m.key,
    native: mode === 'native' ? m : null,
    loaded: mode === 'native' ? !!m.loaded_instances?.length : null,
    quantization: m.quantization?.name || '',
    context: m.loaded_instances?.[0]?.config?.context_length || null,
    size: Number.isFinite(m.size_bytes) ? m.size_bytes / (1024 ** 3) : null
  })).filter(m => typeof m.id === 'string' && m.id);
}
export function makePayload({mode,model,prompt,system,temperature,maxTokens,reasoning}) {
  if (!paths[mode] || !model || !prompt?.trim()) throw new Error('Välj en modell och skriv en prompt.');
  if (!Number.isFinite(temperature) || temperature < 0 || temperature > 1) throw new Error('Temperaturen måste vara mellan 0 och 1.');
  if (!Number.isInteger(maxTokens) || maxTokens < 32 || maxTokens > 8192) throw new Error('Max utdata-token måste vara ett heltal mellan 32 och 8192.');
  if (!['default','off','on','low','medium','high'].includes(reasoning)) throw new Error('Ogiltigt reasoning-läge.');
  if (mode === 'native') return { model, input: prompt.trim(), ...(system.trim() ? {system_prompt:system.trim()} : {}), temperature, max_output_tokens:maxTokens, ...(reasoning !== 'default' ? {reasoning} : {}), stream:false, store:false };
  return { model, messages:[...(system.trim() ? [{role:'system',content:system.trim()}] : []),{role:'user',content:prompt.trim()}], temperature, max_tokens:maxTokens, stream:false };
}
function number(value) { return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null; }
export function parseResponse(data, mode) {
  if (mode === 'native') {
    if (!Array.isArray(data.output)) throw new Error('Native API-svaret saknar output. Kontrollera API-varianten.');
    const s = data.stats || {};
    return {text:data.output.filter(x=>x.type === 'message').map(x=>x.content || '').join('\n\n'), reasoning:data.output.filter(x=>x.type === 'reasoning').map(x=>x.content || '').join('\n\n'), input:number(s.input_tokens), output:number(s.total_output_tokens), speed:number(s.tokens_per_second), ttft:number(s.time_to_first_token_seconds), loadTime:number(s.model_load_time_seconds), reasoningTokens:number(s.reasoning_output_tokens), model:data.model_instance_id || '', finish:null};
  }
  const c = data.choices?.[0];
  if (!c?.message) throw new Error('API-svaret saknar choices[0].message. Kontrollera API-varianten.');
  const s = data.stats || {};
  return {text:typeof c.message.content === 'string' ? c.message.content : '', reasoning:c.message.reasoning_content || '', input:number(data.usage?.prompt_tokens), output:number(data.usage?.completion_tokens), speed:number(s.tokens_per_second), ttft:number(s.time_to_first_token_seconds), loadTime:null, reasoningTokens:number(data.usage?.completion_tokens_details?.reasoning_tokens), model:data.model || '', finish:c.finish_reason};
}
export class ApiError extends Error { constructor(status,message) {super(message);this.status=status;} }
export async function requestJson({base,path,body,token,signal,fetchFn=fetch,bridgeToken}) {
  const headers = body ? {'Content-Type':'application/json'} : {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (bridgeToken) headers['X-Bridge-Token'] = bridgeToken;
  const response = await fetchFn(base + path, {method:body ? 'POST' : 'GET',headers,...(body ? {body:JSON.stringify(body)} : {}),signal,credentials:'omit',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',targetAddressSpace:'local'});
  const text = await response.text(); let data;
  try { data=JSON.parse(text); } catch { if(response.ok) throw new ApiError(response.status,'API:t returnerade inte JSON. Kontrollera adress, port och API-variant.'); }
  if (!response.ok) {
    const detail=data?.error?.message || (typeof data?.error === 'string' ? data.error : data?.message) || text.slice(0,400) || response.statusText;
    const hints={401:'API-token saknas eller är fel. Ange token i Anslutningshjälp.',403:'Åtkomst nekad. Kontrollera API-token och serverinställningar.',404:'Sökvägen eller modellen finns inte. Prova den andra API-varianten och hämta modellistan igen.',429:'Servern är upptagen. Vänta och försök igen.'};
    throw new ApiError(response.status,`HTTP ${response.status} · ${hints[response.status] || detail}${hints[response.status] && detail ? '\n' + detail : ''}`);
  }
  return data;
}
