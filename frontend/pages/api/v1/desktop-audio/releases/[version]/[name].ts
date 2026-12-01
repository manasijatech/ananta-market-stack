import { desktopInstaller } from "@/lib/desktop-installer";

export const config = { api: { bodyParser: false, responseLimit: false } };
export default desktopInstaller(false);
