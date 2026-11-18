'use client';
import React from 'react';
import * as Hover from '@radix-ui/react-hover-card';

/** Supplemental preview only. Callers put every fact in the trigger's accessible name. */
export function HoverCard({children,content}:{children:React.ReactElement;content:React.ReactNode}) {
 return <Hover.Root openDelay={300} closeDelay={100}>
   <Hover.Trigger asChild>{children}</Hover.Trigger>
   <Hover.Portal><Hover.Content className="hover-card" side="top" align="start" sideOffset={8} collisionPadding={12}>
     {content}<Hover.Arrow className="hover-card-arrow"/>
   </Hover.Content></Hover.Portal>
 </Hover.Root>;
}
