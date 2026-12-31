import { Box, Building2, ClipboardList, Cog, Factory, Folder, LucideIcon, Package, Truck } from "lucide-react";

/** The symbol of a master data type. Admins name the types, so common names have one and any other gets the box. */
const ICONS: Record<string, LucideIcon> = {
    project: Folder,
    customer: Building2,
    supplier: Truck,
    part: Package,
    article: Package,
    product: Package,
    material: Package,
    machine: Cog,
    equipment: Cog,
    plant: Factory,
    order: ClipboardList,
};

export function EntityIcon({ type, className }: { type: string; className?: string }) {
    const Icon = ICONS[type] ?? Box;
    return <Icon className={className} aria-hidden />;
}

/** An object's own page, on a knowledge base. */
export const entityHref = (kb: string, type: string, key: string) =>
    `/entities/${encodeURIComponent(type)}/${encodeURIComponent(key)}?kb=${encodeURIComponent(kb)}`;
