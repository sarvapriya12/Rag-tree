/** A circuit tree whose branches radiate from a central Octocat ring and root to a grounded baseline. One colour (currentColor), so it follows the accent. */
export function BrandMark() {
  return <svg viewBox="0 0 64 64" aria-hidden="true" focusable="false" fill="none" stroke="currentColor"
    strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12.5 53H15M18 53H46M49 53H51.5" />
    <path d="M19.5 53C24.5 53 27.6 49.5 27.6 43.5V34.6" />
    <path d="M44.5 53C39.5 53 36.4 49.5 36.4 43.5V34.6" />
    <path d="M29.8 53V38.2" />
    <path d="M34.2 53V42.5C34.2 44.5 36.8 46.8 37.8 53" />
    <circle cx="32" cy="27" r="7.8" />
    <path d="M29.6 34.4V30.4C29.6 29.4 30.1 28.8 30.8 28.4C29.2 28.1 27.7 27.3 27.7 24.9C27.7 24.1 28 23.4 28.5 22.8C28.4 22.4 28.3 21.4 28.7 20.6C28.7 20.6 29.5 20.8 30.8 21.7C31.2 21.6 31.6 21.5 32 21.5C32.4 21.5 32.8 21.6 33.2 21.7C34.5 20.8 35.3 20.6 35.3 20.6C35.7 21.4 35.6 22.4 35.5 22.8C36 23.4 36.3 24.1 36.3 24.9C36.3 27.3 34.8 28.1 33.2 28.4C33.9 28.8 34.4 29.4 34.4 30.4V34.4Z"
      fill="currentColor" stroke="none" />
    <path d="M29.6 31.6C28.4 31.5 27.8 30.8 27.2 30" strokeWidth="1.35" />
    <path d="M32 19.2V10.4" />
    <circle cx="32" cy="8.2" r="2.2" />
    <path d="M29.2 19.8L27.2 17.8V14.4" />
    <circle cx="27.2" cy="12.9" r="1.25" />
    <path d="M34.8 19.8L36.8 17.8V14.4" />
    <circle cx="36.8" cy="12.9" r="1.25" />
    <path d="M27.2 20.8L22.2 15.8V13.4" />
    <circle cx="22.2" cy="11.2" r="2.1" />
    <path d="M36.8 20.8L41.8 15.8V13.4" />
    <circle cx="41.8" cy="11.2" r="2.1" />
    <path d="M25.2 23.2L19.6 19.8V15.8" />
    <circle cx="19.6" cy="14.3" r="0.95" fill="currentColor" stroke="none" />
    <path d="M38.8 23.2L44.4 19.8V15.8" />
    <circle cx="44.4" cy="14.3" r="0.95" fill="currentColor" stroke="none" />
    <path d="M24.2 26H16.6L14.2 23.6V21.2" />
    <circle cx="14.2" cy="19" r="2.1" />
    <path d="M39.8 26H47.4L49.8 23.6V21.2" />
    <circle cx="49.8" cy="19" r="2.1" />
    <path d="M24.2 28.4H16.2L13.8 30.8H11.4" />
    <circle cx="9.2" cy="30.8" r="2.1" />
    <path d="M39.8 28.4H47.8L50.2 30.8H52.6" />
    <circle cx="54.8" cy="30.8" r="2.1" />
    <path d="M25.4 31.8L21.4 34.4H15.6" />
    <circle cx="13.8" cy="34.4" r="1.5" />
    <path d="M27 33.8L23.2 37.6H20" />
    <circle cx="18.6" cy="37.6" r="0.95" fill="currentColor" stroke="none" />
    <path d="M38.6 31.8L42.6 34.4H48.4" />
    <circle cx="50.2" cy="34.4" r="1.5" />
    <path d="M37 33.8L40.8 37.6H44" />
    <circle cx="45.4" cy="37.6" r="0.95" fill="currentColor" stroke="none" />
  </svg>;
}

export default function Brand() {
  return <div className="brand"><BrandMark /><span className="brand-name">DevHive</span></div>;
}
