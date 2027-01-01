import { ArrowLeft, ArrowUpRight } from 'lucide-react';

const VERSION = '3.1';
const UPDATED = '9 de diciembre de 2026';

const SECTIONS = [
  {
    id: 'resumen',
    title: 'En pocas palabras',
    body: [
      'Kinora es un buscador, índice e interfaz para encontrar películas, series, anime y canales de TV en vivo. La información del catálogo viene de terceros, principalmente TMDB.',
      'Kinora no aloja ni almacena archivos de video o audio en sus servidores. Cuando hay reproducción, la proveen terceros.',
      'Kinora no es titular de los derechos de las obras y no garantiza que las fuentes de terceros sean legales en todos los países, estén disponibles o sean seguras. Eres responsable de usar el servicio conforme a la ley de tu país.',
      'Puedes usar el sitio sin cuenta. Si inicias sesión con Google o Discord, aceptas además las reglas de convivencia de la sección 5.',
      'El código de Kinora es abierto, pero la marca, el nombre, el logo y el diseño no se pueden reutilizar (sección 8).',
      'El sitio muestra publicidad y usa cookies (sección 10 y Política de Privacidad).',
      'Debes tener al menos 18 años.'
    ]
  },
  {
    id: 'operador',
    title: '1. Operador y naturaleza del servicio',
    body: [
      '1.1. Operador. El sitio lo opera bajo la marca Kinora una persona natural domiciliada en Colombia que ha elegido no publicar su nombre ni su número de identificación (el «Operador» o «Kinora»). Contacto: contact@kinora.com.co. La identificación por marca, dominio y correo es suficiente para estos Términos, sin perjuicio de revelar la identidad cuando lo exija una autoridad, un proceso legal o la defensa de sus derechos (Política de Privacidad, sección 1).',
      '1.2. Naturaleza. Kinora es una plataforma informativa y de entretenimiento que permite consultar metadatos de obras audiovisuales obtenidos de terceros y ofrece una interfaz para acceder a reproducciones provistas por terceros cuando existen fuentes técnicas.',
      '1.3. Kinora no es un servicio de streaming. No aloja, almacena ni distribuye archivos de video o audio desde sus servidores. No es productor, distribuidor, licenciatario ni titular de derechos sobre las obras. Que una obra aparezca en el catálogo no implica que Kinora tenga licencia sobre ella.',
      '1.4. Actividad instrumental. Kinora indexa, enlaza, integra y, cuando corresponde, actúa como intermediario técnico (por ejemplo, retransmitiendo streams por compatibilidad y privacidad), sin control editorial sobre el contenido alojado por terceros.',
      '1.5. Independencia. Kinora no está afiliada, patrocinada ni certificada por TMDB, Google, Discord, los proveedores de video, los canales de TV ni las redes publicitarias, salvo que se indique expresamente.'
    ]
  },
  {
    id: 'aceptacion',
    title: '2. Aceptación, edad y capacidad',
    body: [
      '2.1. Acceder, navegar o usar el servicio implica aceptar estos Términos. Las autorizaciones sobre datos y cookies se rigen por la Política de Privacidad. Si no estás de acuerdo, no uses el servicio.',
      '2.2. El servicio está dirigido a mayores de dieciocho (18) años. El control parental reduce el contenido adulto, pero no verifica la edad: si un representante legal permite que un menor use el sitio, debe supervisar ese uso.',
      '2.3. Quien actúe en nombre de una persona jurídica declara tener facultades para obligarla.'
    ]
  },
  {
    id: 'servicio',
    title: '3. Descripción del servicio',
    body: [
      '3.1. El servicio puede incluir, entre otras funciones: (a) búsqueda y consulta de títulos y metadatos; (b) fichas con información relacionada; (c) acceso a reproducciones de terceros y a canales de TV en vivo públicos; (d) subtítulos de proveedores externos; (e) listas, historial y preferencias; (f) cuentas, perfiles, logros y notificaciones; (g) comentarios, amigos y mensajes privados, chat global, salas para ver con amigos, chat de texto y de voz, y eventos; (h) aplicación de escritorio; (i) espacios publicitarios; y (j) donaciones voluntarias.',
      '3.2. Cambios. Kinora puede modificar, suspender, limitar o retirar el servicio o cualquier función, proveedor, canal o catálogo, de forma temporal o permanente, con o sin aviso. Las fuentes de reproducción pueden añadirse, rotarse o retirarse sin generar derecho a un resultado concreto.',
      '3.3. Gratuidad y donaciones. El acceso es gratuito. Las donaciones son voluntarias, no dan acceso a funciones adicionales ni generan una relación de consumo, y por su naturaleza (incluidas las hechas en criptomonedas) no son reembolsables. Si en el futuro se ofrecen funciones de pago, sus condiciones se publicarán antes.',
      '3.4. Compatibilidad. El servicio está pensado para navegadores modernos. La reproducción depende de tecnologías del navegador y de terceros, y puede fallar en dispositivos antiguos, con extensiones agresivas o con conexiones limitadas.',
      '3.5. Interfaz interna. Las rutas internas del sitio (por ejemplo, /api/) existen para el funcionamiento de kinora.com.co y de sus aplicaciones oficiales. No se autoriza su uso desde aplicaciones, plugins, bots o clientes de terceros. Quien quiera usar los proveedores puede descargar el código abierto y ejecutarlo en su propia infraestructura (sección 8).'
    ]
  },
  {
    id: 'cuentas',
    title: '4. Cuentas',
    body: [
      '4.1. Las cuentas se crean iniciando sesión con Google o Discord. Kinora no recibe tu contraseña. Eres responsable de la seguridad de la cuenta del proveedor y de la actividad que se realice con tu sesión.',
      '4.2. Tu nombre visible, alias, foto, comentarios, mensajes en eventos y títulos vistos que no ocultes pueden ser visibles para otras personas.',
      '4.3. Puedes dejar de usar tu cuenta en cualquier momento y pedir su eliminación en contact@kinora.com.co (asunto «Kinora – Privacidad»).',
      '4.4. Kinora puede suspender o eliminar cuentas que incumplan estos Términos, incluso sin aviso previo cuando haya riesgo para otras personas o para el servicio.'
    ]
  },
  {
    id: 'convivencia',
    title: '5. Contenido de usuarios y convivencia',
    body: [
      '5.1. Eres responsable de lo que publiques: alias, imágenes y GIF de perfil, comentarios, mensajes de chat, salas y eventos («Contenido de Usuario»). Conservas tus derechos sobre él y concedes a Kinora una licencia gratuita, mundial y no exclusiva para alojarlo, mostrarlo y moderarlo mientras sea necesario para prestar el servicio.',
      '5.2. Está prohibido publicar contenido ilegal; acoso, amenazas o incitación al odio o a la violencia; contenido sexual explícito o cualquier contenido que sexualice a menores; datos personales de otras personas sin su permiso; spam, publicidad no solicitada o estafas; enlaces a malware; o suplantar a otra persona o a Kinora.',
      '5.3. Puedes reportar comentarios y mensajes. Kinora puede ocultar o borrar Contenido de Usuario, silenciar, expulsar o sancionar cuentas, y bloquear direcciones IP, de forma temporal o permanente, cuando incumpla estas reglas. Los moderadores de un evento pueden aplicar estas medidas dentro de él.',
      '5.4. Chat de voz: es una conexión entre participantes y puede exponer tu dirección IP a ellos (Política de Privacidad, sección 4). No grabes ni difundas conversaciones de otras personas sin su consentimiento.',
      '5.5. Salas privadas: sus mensajes están cifrados de extremo a extremo, así que Kinora no puede leerlos. Esto no te exime de cumplir estas reglas, y cualquier participante puede reportar a otro.',
      '5.6. Amigos y mensajes privados: solo puedes escribir por privado a quienes aceptaron tu solicitud de amistad. No envíes solicitudes masivas ni insistas a quien te rechazó o te eliminó. Los mensajes se guardan cifrados en el servidor (Política de Privacidad, sección 4).',
      '5.7. Chat global: es un espacio público para todas las cuentas con sesión y lo modera un sistema automático. No se permiten enlaces, insultos, spam, mensajes repetidos ni escribir todo en mayúsculas. El sistema puede bloquear mensajes y silenciar cuentas de forma temporal; los moderadores pueden borrar mensajes y silenciar cuentas, y tres reportes ocultan un mensaje hasta su revisión. En los chats solo se permite texto, emojis y GIFs.'
    ]
  },
  {
    id: 'uso',
    title: '6. Uso permitido y prohibiciones',
    body: [
      '6.1. Debes usar el sitio conforme a la ley, al orden público y a estos Términos.',
      '6.2. Está prohibido: (a) usar el servicio con fines ilegales o para infringir derechos de terceros; (b) eludir medidas técnicas de protección, controles de acceso, firmas, tokens, cookies de verificación, límites de uso o sistemas de seguridad; (c) hacer scraping masivo, minería automatizada o sobrecargar deliberadamente la infraestructura; (d) acceder al catálogo, a los streams o a la interfaz interna mediante aplicaciones, plugins, extensiones o servicios de terceros no autorizados; (e) falsificar cabeceras, huellas de navegador o metadatos de red; (f) introducir malware o código malicioso; (g) comercializar, revender o explotar el servicio o sus contenidos sin autorización; (h) descargar, grabar, copiar, redistribuir o comunicar públicamente las obras, salvo que lo permita la ley o el titular; (i) presentar el sitio como propio, insinuar una afiliación inexistente o enmarcarlo ocultando su origen; y (j) eliminar o alterar avisos de propiedad o atribuciones.',
      '6.3. El incumplimiento puede llevar a la suspensión inmediata del acceso, al bloqueo de cuentas, direcciones IP o dispositivos, y a las acciones legales que correspondan.'
    ]
  },
  {
    id: 'terceros',
    title: '7. Contenido de terceros, reproducción y TV en vivo',
    body: [
      '7.1. El sitio puede mostrar, integrar, enlazar o retransmitir contenidos, reproductores, canales, subtítulos, anuncios o servicios de terceros («Contenido de Terceros»).',
      '7.2. Kinora no controla el Contenido de Terceros ni a quienes lo alojan, y no garantiza su legalidad, disponibilidad, calidad, idioma, seguridad o permanencia.',
      '7.3. Que exista una ficha o un canal no implica que haya una fuente operativa o legal en todo momento o en todos los países. Algunas fuentes y canales tienen restricciones geográficas.',
      '7.4. Los terceros pueden aplicar sus propias condiciones, usar cookies, mostrar anuncios, abrir ventanas emergentes o redirigir. No instales software ni descargues archivos ofrecidos en ventanas emergentes o redirecciones.',
      '7.5. Proxy y privacidad. Cuando un stream pasa por la infraestructura de Kinora, el tercero de origen puede no ver tu dirección IP. Es una característica de diseño, no una garantía absoluta.',
      '7.6. Eres el único responsable de verificar que tu acceso y uso cumplen la ley aplicable en tu país.'
    ]
  },
  {
    id: 'propiedad',
    title: '8. Código abierto, marca y propiedad intelectual',
    body: [
      '8.1. Código abierto. El código fuente de Kinora es público. Los proveedores y el motor de resolución de streams (carpeta streams/ del repositorio) se publican bajo la licencia MIT: puedes usarlos, modificarlos y redistribuirlos según esa licencia.',
      '8.2. Lo que no se licencia. El nombre Kinora, el logo, la identidad visual, el diseño de la interfaz, los textos originales y el resto del código que no esté bajo una licencia abierta siguen protegidos y no se pueden reproducir, copiar ni usar para crear sitios o aplicaciones parecidos sin autorización escrita. Ver el código no otorga derechos sobre él más allá de lo que diga el archivo LICENSE del repositorio.',
      '8.3. Proyectos derivados. Quien use los proveedores en su propio proyecto debe darle otro nombre y otra identidad visual, no puede presentarlo como Kinora ni como afiliado a Kinora, y es el único responsable de su operación y de su cumplimiento legal.',
      '8.4. Los derechos sobre las obras audiovisuales, marcas de estudios, pósteres, imágenes y metadatos pertenecen a sus titulares. Este producto usa la API de TMDB, pero no está avalado ni certificado por TMDB.',
      '8.5. Usar el sitio no te otorga derechos sobre el software, el diseño o la marca.'
    ]
  },
  {
    id: 'derechos-de-autor',
    title: '9. Derechos de autor: notificación y retiro',
    body: [
      '9.1. Kinora respeta la propiedad intelectual y atiende los avisos de los titulares. Si eres titular o estás autorizado y crees que material accesible desde el sitio te afecta, escribe a contact@kinora.com.co con el asunto «Kinora – Derechos de autor».',
      '9.2. El aviso debe incluir: (a) nombre y datos de contacto de quien notifica y, si actúa por otro, la identificación del representado; (b) la obra protegida; (c) la URL exacta o la ubicación precisa del material; (d) una declaración de buena fe de que no hay autorización; (e) una declaración de veracidad y legitimación; y (f) una firma física o electrónica.',
      '9.3. Kinora revisará los avisos completos y, en principio dentro de los cinco (5) días hábiles siguientes, retirará, desindexará o deshabilitará el acceso al material, sin que ello implique admitir responsabilidad. El borrado definitivo del archivo solo puede hacerlo quien lo aloja.',
      '9.4. Contranotificación: quien considere que un retiro fue un error puede pedir su revisión con el asunto «Kinora – Revisión». Los avisos falsos o engañosos pueden generar responsabilidad. Kinora puede dejar de integrar fuentes que reciban avisos fundados reiterados.'
    ]
  },
  {
    id: 'publicidad',
    title: '10. Publicidad y servicios de terceros',
    body: [
      '10.1. El sitio puede mostrar anuncios de redes publicitarias de terceros, que pueden usar cookies o identificadores según sus políticas. La gestión del consentimiento se explica en la Política de Privacidad.',
      '10.2. Kinora no responde por el contenido de los anuncios ni por las relaciones que establezcas con los anunciantes.',
      '10.3. Los bloqueadores de anuncios son compatibles con el servicio.'
    ]
  },
  {
    id: 'subtitulos',
    title: '11. Subtítulos, idiomas y clasificaciones',
    body: [
      '11.1. Los subtítulos vienen de terceros o de procesos automáticos y pueden estar desincronizados, incompletos o mal traducidos. Las etiquetas de idioma, doblaje y subtítulos son aproximadas.',
      '11.2. El catálogo puede incluir obras para público adulto. Las clasificaciones vienen de terceros, son informativas y no están garantizadas. Decidir qué contenido es apropiado corresponde a cada usuario y, en el caso de menores, a sus representantes.'
    ]
  },
  {
    id: 'disponibilidad',
    title: '12. Disponibilidad y limitaciones técnicas',
    body: [
      '12.1. El servicio se ofrece «tal cual» y «según disponibilidad», sin garantía de resultado.',
      '12.2. Kinora no garantiza que el servicio funcione sin interrupciones ni errores, que sea completamente seguro o que sea compatible con todos los dispositivos.',
      '12.3. Kinora puede aplicar límites de uso, cachés, verificaciones y mecanismos contra el abuso, y suspender temporalmente el acceso a usuarios o redes que comprometan la estabilidad.'
    ]
  },
  {
    id: 'responsabilidad',
    title: '13. Exclusión y limitación de responsabilidad',
    body: [
      '13.1. En la máxima medida permitida por la ley, Kinora, su Operador, colaboradores y proveedores no responden por: (a) daños indirectos, lucro cesante, pérdida de datos o daño reputacional; (b) el Contenido de Terceros, incluidos anuncios, ventanas emergentes, redirecciones o software; (c) el Contenido de Usuario y la conducta de otros usuarios, en salas, chats o eventos; (d) interrupciones, pérdida de listas o preferencias guardadas en tu dispositivo, o fallos de reproducción; (e) ataques de terceros o fuerza mayor; (f) el uso del sitio en contra de la ley o de estos Términos; (g) la exactitud de etiquetas, subtítulos, clasificaciones o metadatos; ni (h) proyectos de terceros que usen el código abierto de Kinora.',
      '13.2. Como el servicio es gratuito, cuando la ley no permita una exclusión total la responsabilidad se limita al mínimo legal obligatorio.',
      '13.3. Nada de lo anterior excluye la responsabilidad por dolo o culpa grave, ni las garantías o derechos de consumidor irrenunciables.'
    ]
  },
  {
    id: 'indemnidad',
    title: '14. Indemnidad',
    body: [
      'Mantendrás indemne a Kinora frente a reclamaciones, sanciones, costos y daños derivados de: (i) el uso indebido del servicio; (ii) el incumplimiento de estos Términos; (iii) la infracción de derechos de terceros; o (iv) el Contenido de Usuario o la conducta que te sea atribuible, en la medida permitida por la ley.'
    ]
  },
  {
    id: 'datos',
    title: '15. Datos personales y cookies',
    body: [
      'El tratamiento de datos y el uso de cookies se rigen por la Política de Privacidad, que forma parte de la relación con el usuario.'
    ]
  },
  {
    id: 'cambios',
    title: '16. Modificaciones',
    body: [
      '16.1. Kinora puede actualizar estos Términos. La versión vigente se publica con su fecha y número de versión, y los cambios importantes se anuncian en el sitio.',
      '16.2. Seguir usando el servicio después de la publicación implica aceptar los cambios, salvo que la ley exija un consentimiento específico.'
    ]
  },
  {
    id: 'terminacion',
    title: '17. Suspensión y terminación',
    body: [
      'Kinora puede negar, restringir o terminar el acceso de inmediato cuando haya incumplimiento, riesgo legal o técnico, o un requerimiento de autoridad. Las disposiciones que por su naturaleza deban subsistir (propiedad intelectual, limitación de responsabilidad, indemnidad y ley aplicable) seguirán vigentes.'
    ]
  },
  {
    id: 'ley',
    title: '18. Ley aplicable y jurisdicción',
    body: [
      '18.1. Estos Términos se rigen por las leyes de la República de Colombia, sin perjuicio de las normas imperativas de protección al consumidor aplicables según tu residencia.',
      '18.2. Las controversias se someten a los jueces competentes de Colombia, salvo que una norma de consumo irrenunciable te otorgue un fuero especial.',
      '18.3. En materia de protección al consumidor y de datos personales, puedes acudir a la Superintendencia de Industria y Comercio.'
    ]
  },
  {
    id: 'generales',
    title: '19. Disposiciones generales',
    body: [
      '19.1. Si una cláusula se declara nula o inaplicable, el resto sigue vigente. 19.2. No ejercer un derecho no implica renunciar a él. 19.3. Estos Términos, junto con la Política de Privacidad, son el acuerdo completo sobre el uso del sitio. 19.4. Los títulos son orientativos. 19.5. Estos Términos se redactan en español; si hay traducciones, prevalece la versión en español. 19.6. Kinora puede ceder estos Términos a un sucesor en la operación del sitio.'
    ]
  },
  {
    id: 'contacto',
    title: '20. Contacto',
    body: [
      'Operador: Kinora (identificado por marca, dominio y correo). Sitio: https://kinora.com.co. Correo: contact@kinora.com.co.',
      'Asuntos sugeridos: «Kinora – Legal», «Kinora – Derechos de autor», «Kinora – Privacidad», «Kinora – Revisión».'
    ]
  },
  {
    id: 'historial',
    title: 'Historial de versiones',
    body: [
      '2.0 (24/10/2026): versión con modelo de anonimato, notificación y retiro, y anexo de atribuciones.',
      '3.0 (09/12/2026): texto en español; cuentas con Google y Discord; reglas de convivencia para comentarios, salas, chat de voz y eventos; TV en vivo; donaciones; prohibición de clientes y plugins no autorizados; código abierto con licencia MIT para los proveedores y reserva de la marca y el diseño.',
      '3.1 (09/12/2026): amigos, mensajes privados y chat global automoderado (secciones 3.1, 5.6 y 5.7).'
    ]
  }
];

export default function Terms() {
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
          <span className="terms__kicker">Legal</span>
          <h1>Términos y condiciones</h1>
          <p>
            Las reglas para usar Kinora: qué es el servicio, qué no es, cómo funciona el contenido de terceros, cómo
            convivir en comentarios y salas, y qué puedes hacer con el código abierto.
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
          </nav>
        </aside>

        <article className="terms__content">
          {SECTIONS.map(section => (
            <section key={section.id} id={section.id} className="terms__section">
              <h2>{section.title}</h2>
              {section.body.map((paragraph, index) => (
                <p key={index}>{paragraph}</p>
              ))}
            </section>
          ))}

          <div className="terms__end">
            <p>¿Preguntas sobre estos Términos?</p>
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
          <a href="/privacy.html">Política de privacidad</a>
          <a href="/">Inicio</a>
        </span>
      </footer>
    </div>
  );
}
