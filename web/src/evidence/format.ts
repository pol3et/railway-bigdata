/** Display only: never change retained values or locators. */
export function safeLink(value:string):string|undefined {
 try {const url=new URL(value);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password?url.href:undefined;}catch{return undefined;}
}
export function sourceDate(value:unknown,withTime=true):string {
 if(typeof value!=='string'||!value)return 'Not held';
 const date=new Date(value);if(!Number.isFinite(date.getTime()))return value;
 const day=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'}).format(date);
 return withTime?`${day}, ${new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'UTC'}).format(date)} UTC`:day;
}
/** Publisher metadata may use a URL as its title. Show its domain, not a naked link. */
export function sourceText(value:string):string {
 return value.replace(/https?:\/\/[^\s<>]+/gi,uri=>{try{return new URL(uri).hostname;}catch{return 'Publisher';}});
}
export function headerLabel(code:string):string {
 const words:Record<string,string>={geo:'Country',GEO:'Country',TIME_PERIOD:'Period',time:'Period',period:'Period',
  OBS_VALUE:'Value',value:'Value',OBS_FLAG:'Status flags',OBS_STATUS:'Observation status',unit:'Unit',UNIT:'Unit',
  freq:'Frequency',FREQ:'Frequency',dataset:'Dataset',DATAFLOW:'Dataset',STRUCTURE:'Structure',STRUCTURE_ID:'Structure identifier'};
 return words[code]??code;
}
