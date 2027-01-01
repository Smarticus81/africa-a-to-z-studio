export interface Selection { takeId:string; startSample:number; endSample:number }
export interface Take { id:string; line_id:string; dialogue_hash:string; filename:string; duration_samples:number; status:string; diagnostics:string[]; waveform:number[] }
export interface Line { id:string; speaker:string; language:string; text:string; dialogueHash:string; startSample:number; endSample:number; missingVoice:boolean; selection:Selection|null; take:Take|null }
export interface Shot { id:string; template:string; assetKey:string; plannedFrames:number; holdFrames:number; direction:string; start:number; end:number; durationFrames:number; extensionFrames:number; lines:Line[] }
export interface Blocker { code:string; target:string; message:string }
export interface Episode { id:string; revision:string; source:string; plan:{title:string; fps:number; totalFrames:number; durationSeconds:number; targetSeconds:number; sourceRevision:string; cast:{id:string;name:string}[];shots:Shot[];blockers:Blocker[];unassigned:{sourceLine:number;text:string}[]}; takes:Take[]; history:{id:string;parent:string|null;created:number}[] }
export interface Job { id:string; revision_id:string; status:string; progress:number; error:string|null; result:{artifacts:string[];report:{frames:number;durationSeconds:number;decoded:boolean}}|null }
