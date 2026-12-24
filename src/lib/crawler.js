// Buscadores y vistas previas de enlaces.
const CRAWLER = /bot|crawler|spider|slurp|facebookexternalhit|whatsapp|telegram|discord|embedly|preview|google-inspectiontool/i;

export const isCrawler = (userAgent = globalThis.navigator?.userAgent) => CRAWLER.test(userAgent || '');
