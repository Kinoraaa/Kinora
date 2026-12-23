import { Fragment } from 'react';
import './RiseTitle.css';

/**
 * Título que sube palabra por palabra desde una máscara. Es el mismo efecto que
 * daba SplitText con GSAP, pero en CSS: lo mueve la GPU y no baja la librería.
 */
export default function RiseTitle({ text, tag: Tag = 'h1', className = '', delay = 42, duration = 1 }) {
  return (
    <Tag key={text} className={`rise-title ${className}`} aria-label={text}>
      {String(text).split(' ').map((word, index) => (
        <Fragment key={index}>
          {index ? ' ' : null}
          <span className="split-word-mask" aria-hidden="true">
            <span style={{ animationDuration: `${duration}s`, animationDelay: `${index * delay}ms` }}>{word}</span>
          </span>
        </Fragment>
      ))}
    </Tag>
  );
}
