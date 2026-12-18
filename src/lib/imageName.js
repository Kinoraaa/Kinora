const IMAGE_EXTENSIONS = new Set(['jpg', 'jpeg', 'jfif', 'png', 'webp', 'avif']);

/**
 * La extensión que cuenta es la primera: «imagen.php.jpg» se rechaza aunque
 * termine en .jpg. Los tramos numéricos («Captura 10.30.15.png») no son
 * extensiones. El servidor no ve el nombre: re-codifica los píxeles igual.
 */
export function isSafeImageName(name) {
  const extensions = String(name || '')
    .toLowerCase()
    .split('.')
    .slice(1)
    .map(part => part.trim())
    .filter(part => part && !/^\d+$/.test(part));
  // Sin extensión (foto pegada desde el portapapeles) decide el tipo MIME.
  return extensions.every(ext => IMAGE_EXTENSIONS.has(ext));
}
