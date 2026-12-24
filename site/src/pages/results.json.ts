// The numbers of this page, for the download in the Data section.
import results from "../data/results.json";

export const GET = () => new Response(JSON.stringify(results, null, 2), { headers: { "Content-Type": "application/json" } });
