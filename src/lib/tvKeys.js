// Teclas de reproducción y de canal de los controles: nombre estándar o código propio de LG y Samsung.
const NAMES = {
  MediaPlayPause: 'playpause', MediaPlay: 'play', MediaPause: 'pause', MediaStop: 'pause',
  MediaRewind: 'rewind', MediaFastForward: 'forward', MediaTrackPrevious: 'rewind', MediaTrackNext: 'forward',
  AudioVolumeUp: 'volup', AudioVolumeDown: 'voldown', AudioVolumeMute: 'mute',
  ChannelUp: 'chup', ChannelDown: 'chdown', PageUp: 'chup', PageDown: 'chdown'
};
const CODES = {
  415: 'play', 19: 'pause', 413: 'pause', 412: 'rewind', 417: 'forward', 10252: 'playpause',
  33: 'chup', 34: 'chdown', 427: 'chup', 428: 'chdown'
};

export const mediaCommand = event => NAMES[event.key] || CODES[event.keyCode] || '';
