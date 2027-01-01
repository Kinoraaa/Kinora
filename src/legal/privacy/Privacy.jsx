import { ArrowLeft, ArrowUpRight, Check } from 'lucide-react';

const VERSION = '3.3';
const UPDATED = '29 de diciembre de 2026';

const SECTIONS = [
  {
    id: 'responsable',
    title: '1. Responsable y modelo de anonimato',
    lead: 'Quién responde por tus datos y por qué publicamos tan poco sobre esa persona.',
    body: [
      'Responsable: Kinora (el «Responsable» o el «Operador»). El sitio lo opera bajo la marca Kinora una persona natural domiciliada en Colombia que ha elegido no publicar su nombre, número de identificación, teléfono ni dirección física. Para todos los efectos de esta Política y de la Ley 1581 de 2012, el Responsable queda suficientemente identificado por su marca (Kinora), su dominio (https://kinora.com.co), su correo de contacto (contact@kinora.com.co) y su país de operación (Colombia).',
      'No publicar el nombre no afecta la validez de las autorizaciones ni el ejercicio de tus derechos, que se atienden por el correo oficial. Kinora podrá revelar su identidad cuando lo exija una autoridad judicial o administrativa competente (incluida la Superintendencia de Industria y Comercio), cuando sea necesario para defender sus derechos o cuando una norma aplicable lo requiera.',
      'Las solicitudes se atienden en contact@kinora.com.co con el asunto «Kinora – Privacidad». No hay atención telefónica ni presencial, por decisión de anonimato y minimización de datos.'
    ]
  },
  {
    id: 'alcance',
    title: '2. Alcance',
    body: [
      'Esta Política aplica a quienes visitan kinora.com.co, a quienes crean una cuenta y a quienes usan sus funciones: buscador, fichas, reproductores, subtítulos, TV en vivo, listas, perfiles, comentarios, amigos, mensajes privados, chat global, salas para ver con amigos, chat de texto y de voz, eventos, logros, notificaciones y la aplicación de escritorio. También cubre los datos tratados mediante cookies, almacenamiento local y registros del servidor.',
      'No regula sitios, reproductores o servicios de terceros enlazados o integrados, que tienen sus propias políticas (sección 9). El sitio está disponible en varios idiomas y se dirige principalmente a Colombia y Latinoamérica, sin excluir otras regiones (sección 11).'
    ]
  },
  {
    id: 'codigo-abierto',
    title: '3. Código abierto y transparencia',
    body: [
      'El código de Kinora es público. Cualquiera puede revisar qué datos se guardan, cómo se usan y cuánto tiempo se conservan. Las claves, la configuración del servidor y las bases de datos con información de usuarios no forman parte del repositorio y nunca se publican.',
      'Si alguien usa el código para montar otro sitio, ese sitio es independiente: su operador es responsable de sus propios datos y esta Política no lo cubre.'
    ]
  },
  {
    id: 'datos',
    title: '4. Datos que tratamos',
    body: ['Tratamos solo lo necesario para que cada función opere. Puedes usar gran parte del sitio sin cuenta.'],
    groups: [
      {
        title: 'Datos técnicos y de navegación (todas las visitas)',
        items: [
          'Dirección IP y ubicación aproximada derivada de ella (país o ciudad).',
          'Navegador, sistema operativo, tipo de dispositivo, idioma y las señales técnicas que el navegador envía (por ejemplo, Client Hints).',
          'Rutas visitadas, fecha y hora, URL de referencia y códigos de error, en los registros del servidor.',
          'Identificadores técnicos firmados para autorizar la reproducción y frenar el abuso (sección 8).'
        ]
      },
      {
        title: 'Datos de la cuenta (solo si inicias sesión con Google o Discord)',
        items: [
          'El identificador que te asigna el proveedor, tu nombre visible, tu foto de perfil y, si el proveedor lo entrega, tu correo electrónico.',
          'Kinora no recibe ni guarda tu contraseña. El token del proveedor se usa una sola vez para leer tu perfil y no se conserva.',
          'Fecha de creación de la cuenta y una cookie de sesión (sección 8).'
        ]
      },
      {
        title: 'Datos de actividad con cuenta',
        items: [
          'Perfil: alias, imágenes o GIF que subas, ajustes y preferencias.',
          'Títulos que marcas como vistos (puedes ocultarlos de tu perfil público), estadísticas de uso y logros.',
          'Canales de TV que guardas como favoritos. Solo los ves tú.',
          'Comentarios, votos, reportes de comentarios, mensajes de sugerencias o errores y notificaciones.',
          'Mensajes y participantes de los eventos públicos.',
          'Direcciones IP asociadas a tu cuenta y sanciones, usadas solo para moderar y prevenir el abuso.'
        ]
      },
      {
        title: 'Salas, chat y voz',
        items: [
          'Salas privadas: los mensajes se cifran de extremo a extremo en tu navegador. El servidor los retransmite, pero no puede leerlos.',
          'Chat de voz: usa WebRTC. La conexión suele ser directa entre participantes, así que los demás pueden ver tu dirección IP; cuando hay un servidor de retransmisión disponible, la conexión puede pasar por él. Para conectarse se consultan servidores STUN públicos (por ejemplo, de Google).',
          'Kinora no graba el audio ni guarda una copia de las conversaciones de voz.'
        ]
      },
      {
        title: 'Amigos, mensajes privados y chat global (solo con cuenta)',
        items: [
          'Solicitudes de amistad enviadas y recibidas, tu lista de amigos y hasta dónde leíste cada conversación.',
          'Mensajes privados entre amigos y mensajes del chat global, con sus respuestas, reacciones con emojis y GIFs. Solo se permite texto, emojis y GIFs: no se pueden enviar imágenes, videos, audios ni archivos.',
          'Cifrado: el texto de cada mensaje se guarda cifrado (AES-256-GCM) con una clave que solo existe en el servidor de Kinora y nunca se publica con el código. Viaja por HTTPS. No es cifrado de extremo a extremo: el servidor puede descifrarlo para mostrarlo y, en el chat global, para moderarlo.',
          'Los mensajes no incluyen tu dirección IP ni tu correo, y a tus amigos solo se les muestra tu nombre visible, tu @usuario y tu foto. Para indicar «en línea» se usa la última actividad del panel, sin guardarla en la base de datos.',
          'Los GIFs se buscan y se cargan a través del servidor de Kinora, así GIPHY no recibe tu dirección IP.',
          'Moderación del chat global: un sistema automático bloquea enlaces, insultos, spam y mensajes repetidos, y puede silenciar temporalmente a quien insiste. Se guardan los reportes, los avisos de moderación de los últimos 10 minutos y los silencios vigentes.',
          'Mensajes a Kinora: lo que envías en Feedback y la conversación que sigue los ven tú y los moderadores de Kinora. Las respuestas del chat se guardan cifradas igual que los demás mensajes; el envío inicial se guarda como texto.'
        ]
      },
      {
        title: 'Datos sin cuenta',
        items: [
          'Búsquedas, títulos consultados o reproducidos, idioma de audio y subtítulos, y el proveedor de reproducción elegido.',
          'Un registro diario de reproducciones por navegador y red, sin nombre ni correo, para aplicar los límites de uso de visitantes.',
          'Consultas sin resultado, de forma agregada, para mejorar el catálogo.'
        ]
      },
      {
        title: 'Datos en tu dispositivo',
        items: [
          'Listas, historial local, preferencias, modo TV, caché de subtítulos, claves de las salas cifradas y tu elección de cookies se guardan en el almacenamiento local del navegador (Anexo I).'
        ]
      },
      {
        title: 'Comunicaciones',
        items: [
          'Nombre o seudónimo, correo y contenido del mensaje cuando escribes al correo oficial, incluidos los avisos de derechos de autor y las solicitudes de privacidad.'
        ]
      }
    ],
    body2: [
      'Datos que no pedimos: Kinora no solicita datos sensibles (salud, biometría, creencias, vida sexual, origen étnico, entre otros) ni datos de pago. Los títulos que ves pueden reflejar tus gustos, pero no se usan para deducir categorías sensibles.',
      'Lo que publicas es visible para otros: tu alias, foto, comentarios, mensajes de eventos y los títulos vistos que no ocultes se muestran a otras personas según la función.'
    ]
  },
  {
    id: 'finalidades',
    title: '5. Para qué usamos los datos',
    body: [
      'Usamos los datos para: (a) prestar, mantener y mejorar el servicio; (b) permitir la búsqueda, la navegación, la reproducción, los subtítulos y la TV en vivo; (c) gestionar tu cuenta, perfil, logros, notificaciones y funciones sociales; (d) moderar comentarios y chats y aplicar sanciones; (e) proteger el servicio contra fraude, abuso, scraping, clientes no autorizados y ataques; (f) elaborar estadísticas agregadas y diagnósticos técnicos; (g) atender solicitudes, reclamos y avisos legales; (h) mostrar publicidad, personalizada solo con tu autorización; y (i) cumplir obligaciones legales y defender derechos.',
      'No usaremos tus datos para finalidades distintas sin informarte y, cuando la ley lo exija, sin pedir una nueva autorización.'
    ]
  },
  {
    id: 'bases',
    title: '6. Bases legales y autorización',
    body: [
      'Colombia: el tratamiento requiere autorización previa, expresa e informada, salvo las excepciones legales. Se otorga, por ejemplo, al aceptar o configurar el aviso de cookies, al iniciar sesión con Google o Discord después de ver esta Política o al escribir al correo oficial. El silencio no se presume autorización.',
      'Los datos técnicos estrictamente necesarios para entregar el sitio y mantenerlo seguro se tratan por tu solicitud de acceso, por el interés legítimo de Kinora en la seguridad y la prevención del abuso, y para cumplir obligaciones legales.',
      'Las cookies no esenciales y la publicidad personalizada solo se activan con tu autorización, que puedes cambiar o retirar en cualquier momento (sección 8).'
    ]
  },
  {
    id: 'principios',
    title: '7. Principios',
    body: [
      'Kinora aplica los principios de legalidad, finalidad, libertad, veracidad, transparencia, acceso y circulación restringida, seguridad y confidencialidad. Además sigue su propio criterio: mientras menos datos identificables, mejor. Por eso prefiere guardar la información en tu dispositivo, cifra las salas privadas y pasa los streams por su proxy para que los terceros no vean tu IP.'
    ]
  },
  {
    id: 'cookies',
    title: '8. Cookies y almacenamiento local',
    body: [
      'El sitio usa cookies propias y de terceros, almacenamiento local (localStorage, sessionStorage, IndexedDB) y tecnologías similares. El inventario concreto está en el Anexo I.',
      'Cookies propias necesarias: la cookie de sesión (kinora_session) mantiene tu cuenta abierta hasta 30 días; la cookie de visita (kinora_media_visit, 24 horas) y la de reproducción (kinora_media, hasta 8 horas) están firmadas y se atan a tu red; sirven para que el catálogo y los videos solo se usen desde el sitio y no desde clientes que lo copian. No sirven para publicidad y no necesitan consentimiento.',
      'Verificación de seguridad: la red de distribución y seguridad (Cloudflare) puede fijar sus propias cookies y, en algunas reproducciones, mostrar una verificación (Turnstile) para distinguir personas de bots.',
      'Aviso de cookies: en la primera visita puedes aceptar, rechazar o configurar las categorías no esenciales (analítica y publicidad personalizada). Rechazar debe ser tan fácil como aceptar. Puedes cambiar tu elección desde el enlace «Cookies» del pie de página o borrar los datos del sitio desde tu navegador.',
      'Si rechazas: el sitio sigue funcionando. Puede seguir apareciendo publicidad no personalizada, y algunos terceros cuyo contenido carga tu navegador directamente (imágenes, tráileres, anuncios) pueden fijar sus propias cookies. Kinora intenta respetar la señal Global Privacy Control donde la ley la reconoce.',
      'Publicidad de Google: cuando se muestran anuncios de Google, Kinora puede usar Google Consent Mode para que las etiquetas respeten tu elección. Puedes administrar la publicidad personalizada en https://adssettings.google.com. Cómo usa Google los datos de sus socios: https://policies.google.com/technologies/partner-sites'
    ]
  },
  {
    id: 'terceros',
    title: '9. Terceros, encargados y transferencias',
    body: [
      'Intervienen: proveedores de hosting y servidores; red de distribución, proxy y seguridad; inicio de sesión (Google y Discord); metadatos e imágenes del catálogo (TMDB); subtítulos; fuentes de video y canales de TV de terceros; publicidad; servidores STUN o de retransmisión para la voz; y correo electrónico (Anexo II).',
      'Conexiones directas: para mostrar pósteres, tráileres, anuncios, algunos reproductores o la voz entre participantes, tu navegador puede conectarse directamente con terceros, que reciben tu IP, tu navegador y otros datos técnicos y pueden fijar sus propias cookies. Kinora no controla ese tratamiento.',
      'Efecto proxy: cuando un stream pasa por la infraestructura de Kinora, el tercero de origen ve la IP del servidor y no la tuya. Es una decisión de diseño, aunque no es una garantía absoluta porque depende del proveedor y del modo de carga.',
      'Transferencias internacionales: los servidores y proveedores pueden estar fuera de Colombia (por ejemplo, en Estados Unidos o la Unión Europea). Se realizan con base en las excepciones legales aplicables, incluida tu autorización expresa, y con condiciones de seguridad y confidencialidad para los encargados.',
      'Kinora no vende ni cede bases de datos de usuarios. La publicidad de terceros puede considerarse «venta» o «compartir» datos según algunas leyes estatales de EE. UU. (sección 11).'
    ]
  },
  {
    id: 'derechos',
    title: '10. Tus derechos (Colombia)',
    body: [
      'Según la Ley 1581 de 2012 puedes: (a) conocer, actualizar y rectificar tus datos; (b) pedir prueba de la autorización; (c) saber cómo se han usado; (d) presentar quejas ante la SIC después de agotar el trámite con Kinora; (e) revocar la autorización y pedir la supresión, salvo un deber legal o contractual de conservarlos; y (f) acceder gratis a tus datos al menos una vez al mes y cada vez que esta Política cambie de forma sustancial.',
      'Cómo ejercerlos: escribe a contact@kinora.com.co con el asunto «Kinora – Privacidad». Indica tu solicitud y, si tienes cuenta, el proveedor con el que inicias sesión y tu nombre visible, y escribe desde el correo asociado a esa cuenta cuando sea posible, para verificar que eres tú. Puedes pedir el borrado completo de tu cuenta y de lo que publicaste. Sin cuenta, ubicamos los datos por referencias técnicas (fecha, IP), y algunos pueden no ser atribuibles a ti con certeza; en ese caso te lo explicaremos.',
      'Plazos: consultas, máximo diez (10) días hábiles, prorrogables cinco (5) más con aviso. Reclamos (corrección, actualización, supresión o revocatoria), máximo quince (15) días hábiles, prorrogables ocho (8) más con aviso; si el reclamo está incompleto, te pediremos completarlo en cinco (5) días y, si pasan dos (2) meses sin respuesta, se entenderá desistido. Si no quedas satisfecho, puedes acudir a la Superintendencia de Industria y Comercio: https://www.sic.gov.co'
    ]
  },
  {
    id: 'otras-jurisdicciones',
    title: '11. Usuarios en otros países',
    body: [
      'Espacio Económico Europeo, Reino Unido y Suiza (RGPD): las bases son el consentimiento (cookies no esenciales y publicidad personalizada), el interés legítimo (seguridad, prevención del abuso y mejora del servicio), la ejecución del servicio que solicitas (cuenta y funciones sociales) y el cumplimiento de obligaciones legales. Tienes derecho de acceso, rectificación, supresión, limitación, portabilidad y oposición, y a retirar tu consentimiento en cualquier momento. Puedes reclamar ante tu autoridad de control.',
      'Estados Unidos (California y estados con leyes de privacidad): no vendemos información personal por dinero. Puedes oponerte a la «venta» o al «compartir» con fines publicitarios desde «Cookies», con la señal GPC o escribiendo al correo oficial, y pedir conocer, acceder, corregir o borrar tus datos sin sufrir discriminación.',
      'Latinoamérica: Kinora atenderá solicitudes equivalentes de usuarios de México (LFPDPPP), Brasil (LGPD), Argentina (Ley 25.326), Chile (Ley 19.628 y su reforma), Perú (Ley 29733), Ecuador (LOPDP), Uruguay (Ley 18.331), Paraguay (Ley 6534) y otros países, en la medida aplicable (Anexo III).'
    ]
  },
  {
    id: 'menores',
    title: '12. Menores de edad',
    body: [
      'El servicio está dirigido a mayores de dieciocho (18) años y no recoge de forma intencional datos de niños, niñas y adolescentes. El control parental reduce el contenido adulto, pero no verifica la edad. Si un representante legal cree que un menor entregó datos o creó una cuenta, puede pedir su supresión por el correo oficial.'
    ]
  },
  {
    id: 'conservacion',
    title: '13. Conservación',
    body: [
      'Conservamos los datos solo el tiempo necesario. Plazos de referencia: registros técnicos del servidor, hasta 90 días; datos de la cuenta y lo que publicaste, mientras la cuenta exista o hasta que pidas su supresión; IPs asociadas a cuentas y sanciones, mientras sean necesarias para la moderación; registro diario de reproducciones de visitantes, hasta 90 días; mensajes de chat de las salas, solo mientras la sala está activa; mensajes privados entre amigos, mientras exista tu cuenta o hasta que los borres (al borrar un mensaje se elimina su contenido); chat global, como máximo 14 días o los últimos 800 mensajes; solicitudes y correos, el tiempo de su trámite más 2 años; avisos de derechos de autor, 5 años; datos en tu dispositivo, hasta que los borres.',
      'Kinora puede borrar o anonimizar antes los datos que ya no necesite.'
    ]
  },
  {
    id: 'seguridad',
    title: '14. Seguridad e incidentes',
    body: [
      'Kinora aplica medidas razonables: HTTPS, cookies HttpOnly y firmadas, cifrado de extremo a extremo en las salas privadas, cifrado de los mensajes de amigos y del chat global en el servidor, control de acceso a la infraestructura, límites de uso, proxy para no exponer tu IP a terceros y minimización de datos en el servidor. Las claves y las bases de datos no se publican con el código. Ningún sistema es invulnerable: mantén tu navegador al día y desconfía de las ventanas emergentes de los reproductores de terceros.',
      'Si un incidente pone en riesgo tus datos, Kinora informará a la SIC según la ley y, cuando corresponda, a las personas afectadas, explicando qué pasó, qué datos se comprometieron y qué medidas se tomaron.'
    ]
  },
  {
    id: 'publicidad',
    title: '15. Publicidad y decisiones automatizadas',
    body: [
      'Kinora muestra publicidad de terceros para sostener el servicio gratuito. La publicidad contextual puede cargarse sin aceptar cookies no esenciales; la personalizada depende de tu elección. Kinora usa sistemas automáticos para detectar abuso (por ejemplo, límites de uso y bloqueo de clientes no autorizados), pero no toma decisiones automatizadas con efectos jurídicos significativos sobre ti. Los bloqueadores de anuncios son compatibles con el servicio.'
    ]
  },
  {
    id: 'cambios',
    title: '16. Cambios a esta Política',
    body: [
      'Kinora puede actualizar esta Política por cambios legales, técnicos o del servicio. La versión vigente se publica con su fecha y número de versión, y los cambios importantes se anuncian en el sitio. Si cambian las finalidades, pediremos una nueva autorización. El historial de versiones está en el Anexo IV.'
    ]
  },
  {
    id: 'contacto',
    title: '17. Contacto',
    body: ['Correo: contact@kinora.com.co (asunto sugerido: «Kinora – Privacidad»). Sitio: https://kinora.com.co.']
  }
];

const COOKIES = [
  ['Necesaria', 'kinora_session (cookie HttpOnly)', 'Kinora', 'Mantener tu sesión iniciada', 'Hasta 30 días', 'No'],
  ['Necesaria', 'kinora_media_visit (cookie firmada)', 'Kinora', 'Comprobar que el catálogo se pide desde el sitio', '24 horas', 'No'],
  ['Necesaria', 'kinora_media (cookie firmada)', 'Kinora', 'Autorizar la reproducción y frenar el abuso', 'Hasta 8 horas', 'No'],
  ['Necesaria', 'Cookies de seguridad de Cloudflare / Turnstile', 'Cloudflare', 'Mitigar bots y ataques', 'Minutos a horas', 'No'],
  ['Necesaria', 'kinora:consent (localStorage)', 'Kinora', 'Recordar tu elección de cookies', 'Hasta que la borres', 'No'],
  ['Funcional', 'kinora:auth-session, kinora:profile (localStorage)', 'Kinora', 'Mostrar tu cuenta y perfil sin recargar', 'Hasta cerrar sesión', 'No'],
  ['Funcional', 'kinora:mi-lista, kinora:history:*, kinora:settings (localStorage)', 'Kinora', 'Listas, historial y preferencias en tu dispositivo', 'Hasta que los borres', 'No'],
  ['Funcional', 'kinora-catalogo-*, kinora-tv-* (Cache Storage), kinora:catalogo-seguro (localStorage)', 'Kinora', 'Mostrar el catálogo y los canales sin volver a descargarlos', 'Hasta 30 días o hasta que los borres', 'No'],
  ['Funcional', 'kinora:sub:v1:* (localStorage / IndexedDB)', 'Kinora', 'Reutilizar subtítulos descargados', 'Hasta que se purguen', 'No'],
  ['Funcional', 'kinora:friends-panel (sessionStorage), kinora:friends-dock-x, kinora:guest-notices-read (localStorage)', 'Kinora', 'Estado y posición del panel de amigos y anuncios leídos sin cuenta', 'Hasta cerrar la pestaña o borrarlos', 'No'],
  ['Funcional', 'kinora:e2e:*, kinora:chat-* (localStorage)', 'Kinora', 'Claves de salas cifradas y ajustes del chat y micrófono', 'Hasta que los borres', 'No'],
  ['Analítica', 'Según el proveedor (p. ej. _ga, _ga_*)', 'Proveedor de analítica', 'Medir el uso de forma agregada', '13 a 24 meses', 'Sí'],
  ['Publicidad', 'Según el proveedor (p. ej. __gads, __gpi, IDE)', 'Red publicitaria y socios', 'Segmentación, medición y frecuencia', 'Hasta 13 meses', 'Sí'],
  ['Contenido de terceros', 'Según el proveedor (p. ej. YouTube)', 'Proveedor del contenido', 'Reproducir tráileres o reproductores integrados', 'Sesión a 12 meses', 'Depende de la carga']
];

const THIRD_PARTIES = [
  ['Hosting y servidores', 'Encargado', 'Ejecutar el backend y servir el sitio', 'Fuera de Colombia (p. ej. EE. UU.)'],
  ['Cloudflare (red, proxy y seguridad)', 'Encargado', 'Distribución, caché, proxy de medios y mitigación de abuso', 'Red global'],
  ['Google y Discord (inicio de sesión)', 'Responsable independiente', 'Autenticación con tu cuenta', 'Global'],
  ['TMDB (metadatos e imágenes)', 'Responsable independiente', 'Sinopsis, pósteres, calificaciones e identificadores', 'Global'],
  ['Fuentes de video y canales de TV', 'Responsable independiente', 'Streams de reproducción', 'Variable'],
  ['Proveedores de subtítulos', 'Responsable independiente', 'Subtítulos', 'Variable'],
  ['GIPHY (búsqueda de GIFs)', 'Responsable independiente', 'Buscar y servir GIFs; las consultas y las imágenes pasan por el servidor de Kinora', 'Global'],
  ['Servidores STUN / retransmisión', 'Encargado o independiente', 'Conectar el chat de voz', 'Global'],
  ['Red publicitaria y socios (p. ej. Google AdSense)', 'Responsable independiente', 'Anuncios y medición', 'Global'],
  ['Proveedor de correo', 'Encargado', 'Recibir y responder mensajes', 'Global']
];

const JURISDICTIONS = [
  ['Colombia', 'Ley 1581 de 2012 y decretos reglamentarios', 'Conocer, actualizar, rectificar, pedir prueba de la autorización, ser informado, quejarse ante la SIC, revocar y suprimir'],
  ['EEE / Reino Unido / Suiza', 'RGPD, UK GDPR, LPD', 'Acceso, rectificación, supresión, limitación, portabilidad, oposición y retiro del consentimiento'],
  ['California y otros estados de EE. UU.', 'Leyes estatales de privacidad', 'Conocer, acceder, corregir, borrar, oponerse a la venta o al compartir y no discriminación'],
  ['México', 'LFPDPPP', 'Acceso, rectificación, cancelación, oposición y revocación'],
  ['Brasil', 'LGPD', 'Confirmación, acceso, corrección, anonimización, portabilidad, eliminación e información'],
  ['Argentina, Chile, Perú, Ecuador, Uruguay, Paraguay', 'Leyes locales de protección de datos', 'Acceso, rectificación, supresión, oposición y derechos equivalentes']
];

const VERSIONS = [
  ['1.0', '23/10/2026', 'Versión inicial'],
  ['1.1', '23/10/2026', 'Ajustes de estructura y cookies'],
  ['2.0', '24/10/2026', 'Modelo de anonimato del Operador, sección de cookies reescrita, efecto proxy, incidentes, conservación y jurisdicciones; Anexos I a IV'],
  ['2.1', '26/10/2026', 'Publicidad contextual sin consentimiento de cookies no esenciales; la personalización sigue siendo opcional'],
  ['3.0', '09/12/2026', 'Texto en español; cuentas con Google y Discord, perfiles, comentarios, salas cifradas, chat de voz, eventos y logros; cookies de sesión, visita y reproducción; IPs para moderación; código abierto; derecho a borrar la cuenta'],
  ['3.1', '09/12/2026', 'Amigos, mensajes privados y chat global automoderado; cifrado de los mensajes en el servidor; GIFs servidos por Kinora; conservación de chats; anuncios para visitantes sin cuenta'],
  ['3.2', '27/12/2026', 'Conversaciones privadas de feedback entre quien escribe y los moderadores'],
  ['3.3', '29/12/2026', 'Copia del catálogo y de los canales en el navegador; canales de TV favoritos']
];

const AnnexTable = ({ title, head, rows }) => (
  <section className="terms__section privacy__annex">
    <h2>{title}</h2>
    <div className="privacy__table-wrap">
      <table>
        <thead>
          <tr>
            {head.map(cell => (
              <th key={cell}>{cell}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </section>
);

export default function Privacy() {
  return (
    <div className="terms">
      <header className="terms__bar">
        <a className="terms__brand" href="/">
          <img src="/assets/kinora-logo.svg" alt="" width={22} height={22} />
          Kinora
        </a>
        <a className="terms__back" href="/">
          <ArrowLeft size={15} />
          Volver a Kinora
        </a>
      </header>

      <div className="terms__hero">
        <div className="terms__hero-inner">
          <span className="terms__kicker">Privacidad</span>
          <h1>Tus datos, al mínimo.</h1>
          <p>
            Qué tratamos, para qué y qué evitamos a propósito. Sin venta de datos, con salas cifradas y lo menos posible
            en nuestros servidores. Y como el código es abierto, puedes comprobarlo.
          </p>
          <div className="terms__meta">
            <span>Versión {VERSION}</span>
            <span>Última actualización: {UPDATED}</span>
            <span>kinora.com.co</span>
          </div>
        </div>
      </div>

      <div className="terms__layout">
        <aside className="terms__index" aria-label="Contenido">
          <p>Contenido</p>
          <nav>
            {SECTIONS.map(section => (
              <a key={section.id} href={`#${section.id}`}>
                {section.title}
              </a>
            ))}
            <a href="#anexos">Anexos</a>
          </nav>
        </aside>

        <article className="terms__content">
          {SECTIONS.map(section => (
            <section key={section.id} id={section.id} className="terms__section">
              <h2>{section.title}</h2>
              {section.lead ? <p className="terms__lead">{section.lead}</p> : null}
              {section.body.map((paragraph, index) => (
                <p key={index}>{paragraph}</p>
              ))}
              {section.groups
                ? section.groups.map(group => (
                    <div key={group.title} className="privacy__group">
                      <h3>{group.title}</h3>
                      <ul>
                        {group.items.map(item => (
                          <li key={item}>
                            <Check size={12} />
                            <span>{item}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))
                : null}
              {section.body2 ? section.body2.map((paragraph, index) => <p key={`b${index}`}>{paragraph}</p>) : null}
            </section>
          ))}

          <div className="terms__section" id="anexos">
            <h2>Anexos</h2>
            <p className="terms__lead">El detalle detrás de la Política.</p>
            <p>
              Inventario de cookies y almacenamiento, terceros que intervienen, derechos por jurisdicción e historial de
              versiones.
            </p>
          </div>

          <AnnexTable
            title="Anexo I — Cookies y almacenamiento"
            head={['Categoría', 'Nombre / clave', 'Proveedor', 'Finalidad', 'Duración', '¿Consentimiento?']}
            rows={COOKIES}
          />

          <AnnexTable
            title="Anexo II — Terceros, rol y ubicación"
            head={['Tercero / categoría', 'Rol', 'Finalidad', 'Ubicación habitual']}
            rows={THIRD_PARTIES}
          />

          <AnnexTable
            title="Anexo III — Derechos por jurisdicción"
            head={['Jurisdicción', 'Norma de referencia', 'Derechos principales']}
            rows={JURISDICTIONS}
          />

          <AnnexTable title="Anexo IV — Historial de versiones" head={['Versión', 'Fecha', 'Cambios']} rows={VERSIONS} />

          <div className="terms__end">
            <p>¿Preguntas sobre esta Política?</p>
            <a href="mailto:contact@kinora.com.co">
              contact@kinora.com.co
              <ArrowUpRight size={14} />
            </a>
          </div>
        </article>
      </div>

      <footer className="terms__foot">
        <span>© {new Date().getFullYear()} Kinora</span>
        <span>
          <a href="/terms.html">Términos y condiciones</a>
          <a href="/">Inicio</a>
        </span>
      </footer>
    </div>
  );
}
