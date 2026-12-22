import './SmartAvatar.css';

/** Cara del modo inteligente: dormida, despierta o buscando. */
export default function SmartAvatar({ awake = false, busy = false }) {
  return (
    <span className="smart-avatar" data-awake={awake ? '' : undefined} data-busy={busy ? '' : undefined} aria-hidden="true">
      <span><i /><i /></span>
    </span>
  );
}
