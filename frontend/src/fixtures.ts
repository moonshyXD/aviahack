import instruction from "./samples/D17.txt?raw";
import regulation from "./samples/R63.txt?raw";
import appendix from "./samples/P84-v3.txt?raw";
import revision from "./samples/P84-v4.txt?raw";
import frostInstruction from "./samples/D53.txt?raw";
import frostRegulation from "./samples/R42.txt?raw";

export interface Sample {
  name: string;
  text: string;
}
export const analysisDate = "2026-04-01";
export const cedar: Sample[] = [
  { name: "D17.txt", text: instruction },
  { name: "R63.txt", text: regulation },
  { name: "P84.txt", text: appendix },
];
export const nextAppendix: Sample = { name: "P84.txt", text: revision };
export const frost: Sample[] = [
  { name: "D53.txt", text: frostInstruction },
  { name: "R42.txt", text: frostRegulation },
];
