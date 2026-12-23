// Palabras que forman parte de las URL en cada idioma: [películas, series, mi lista, historial].
// Copia mínima de los diccionarios para reconocer enlaces en cualquier idioma sin
// descargarlos todos. tests/i18n.test.mjs falla si dejan de coincidir.
export const ROUTE_WORDS = {
  ar: ['أفلام', 'مسلسلات', 'قائمتي', 'السجل'],
  de: ['Filme', 'Serien', 'Meine Liste', 'Verlauf'],
  en: ['Movies', 'Series', 'My list', 'History'],
  es: ['Películas', 'Series', 'Mi lista', 'Historial'],
  fr: ['Films', 'Séries', 'Ma liste', 'Historique'],
  hi: ['फ़िल्में', 'सीरीज़', 'मेरी सूची', 'इतिहास'],
  id: ['Film', 'Serial', 'Daftar saya', 'Riwayat'],
  it: ['Film', 'Serie', 'La mia lista', 'Cronologia'],
  ja: ['映画', 'ドラマ', 'マイリスト', '履歴'],
  ko: ['영화', '시리즈', '내 목록', '기록'],
  pt: ['Filmes', 'Séries', 'Minha lista', 'Histórico'],
  ru: ['Фильмы', 'Сериалы', 'Мой список', 'История'],
  tr: ['Filmler', 'Diziler', 'Listem', 'Geçmiş'],
  vi: ['Phim lẻ', 'Phim bộ', 'Danh sách của tôi', 'Lịch sử'],
  zh: ['电影', '剧集', '我的列表', '历史记录']
};
