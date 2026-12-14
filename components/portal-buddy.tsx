// Small ink version of the homepage robot, carrying a pass at check-in.
export function PortalBuddy({ checkIn }: { checkIn: boolean }) {
  return (
    <svg className="portal-buddy" aria-hidden="true" viewBox="0 0 128 96"
      fill="none" stroke="#19182c" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      <path stroke="currentColor" d="M9 87Q57 84 106 87M32 93H80M12 24L5 20M18 16L15 8"/>
      <g className="buddy-wave">
        <path fill="#bcb4fc" d="M77 63Q89 64 95 49L103 54Q97 74 79 74Z"/>
        <path fill="#fffdf7" d="M94 54C80 39 89 34 93 42C89 22 99 22 100 39C103 17 111 26 107 40C119 25 122 39 110 48Q105 57 94 54Z"/>
        <path d="M94 43Q101 44 100 49"/>
      </g>
      <path fill="#bcb4fc" d="M35 78L47 77L46 86H26Q24 80 35 78ZM66 76H78Q87 80 84 86H65Z"/>
      <path fill="#fffdf7" d="M36 53H75Q84 59 78 78Q61 83 34 79Q29 61 36 53Z"/>
      <path fill="#e4fb9d" d="M53 65L58 70L67 61L70 65L59 76L50 68Z"/>
      <g transform="rotate(-7 54 38)">
        <path d="M54 20V10" stroke="#8277dd" strokeWidth="4"/>
        <circle cx="54" cy="8" r="5" fill="#e4fb9d"/>
        <rect x="15" y="29" width="79" height="19" rx="6" fill="#bcb4fc"/>
        <rect x="21" y="17" width="66" height="42" rx="11" fill="#fffdf7"/>
        <rect x="28" y="23" width="53" height="29" rx="8" fill="#242238"/>
        <path stroke="#e4fb9d" strokeWidth="4" d="M43 33V38M65 33V38"/>
        <path stroke="#fff" d="M50 42Q54 47 58 42"/>
      </g>
      {checkIn && <g transform="rotate(12 28 67)">
        <rect x="7" y="54" width="38" height="23" rx="3" fill="#e4fb9d"/>
        <path d="M14 62H25M14 68H21M34 58V59M34 65V66M34 71V72"/>
      </g>}
      <rect x="21" y="63" width="15" height="13" rx="6" fill="#fffdf7"/>
      <path stroke="currentColor" d="M112 12Q112 20 120 20Q112 20 112 28Q112 20 104 20Q112 20 112 12Z"/>
    </svg>
  );
}
