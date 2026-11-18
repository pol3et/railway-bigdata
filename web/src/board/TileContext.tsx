'use client';
import {createContext} from 'react';
export const TileContext = createContext<{valuesOpen:boolean; setValuesOpen:(open:boolean)=>void} | null>(null);
