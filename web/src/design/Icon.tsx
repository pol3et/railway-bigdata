import React from 'react';
const paths = {
 'thumb-up':'M6 9v8H3V9h3Zm0 0 4-6h2v5h4l1 2-2 7H6',
 'thumb-down':'M6 11V3H3v8h3Zm0 0 4 6h2v-5h4l1-2-2-7H6',
 copy:'M7 7h10v10H7V7ZM3 13V3h10', more:'M4 10h.01M10 10h.01M16 10h.01',
 refresh:'M16 7a6 6 0 1 0 0 6M16 3v4h-4', 'arrow-left':'m9 4-6 6 6 6M3 10h14',
 'arrow-right':'m11 4 6 6-6 6M3 10h14', send:'M10 17V3m-6 6 6-6 6 6', stop:'M5 5h10v10H5z',
 locate:'M10 2v4m0 8v4M2 10h4m8 0h4M6 6h8v8H6z', external:'M11 3h6v6m0-6-8 8M7 3H3v14h14v-4',
 sidebar:'M3 3h14v14H3zM7 3v14', source:'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm0 4v4m0 3h.01',
 'lock-dots':'M5 9h10v8H5zM7 9V6a3 3 0 0 1 6 0v3M8 13h.01m4 0h.01', check:'m4 10 4 4 8-8',
 spark:'m10 2 2 6 6 2-6 2-2 6-2-6-6-2 6-2z', chevron:'m7 4 6 6-6 6', close:'m5 5 10 10M5 15 15 5',
 pause:'M7 4v12M13 4v12', alert:'M10 3 2 17h16L10 3Zm0 5v4m0 2h.01', empty:'M4 4h12v12H4z',
} as const;
export type IconName=keyof typeof paths;
export function Icon({name,filled=false,className=''}:{name:IconName;filled?:boolean;className?:string}) {
 return <svg className={`icon ${className}`} width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false" fill={filled?'currentColor':'none'} stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]}/></svg>;
}
