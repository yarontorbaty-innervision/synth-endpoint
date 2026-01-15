/**
 * Predefined presets for workflow generation
 */

const PRESETS = {
    // Business type presets - describe the industry context
    business: {
        restaurant: {
            name: "Restaurant / Food Service",
            context: "restaurant and food service industry",
            vendors: "food distributors, produce suppliers, beverage vendors",
            workflows: [
                "vendor payment processing",
                "inventory ordering",
                "supplier invoice management",
                "food cost tracking"
            ],
            dataTypes: {
                vendor_name: ["Sysco Foods", "US Foods", "Fresh Point", "Gordon Food Service"],
                product: ["Produce", "Meat & Poultry", "Dairy", "Dry Goods", "Beverages"]
            }
        },
        medical: {
            name: "Medical Clinic / Healthcare",
            context: "medical clinic and healthcare",
            vendors: "medical suppliers, pharmaceutical distributors, equipment vendors",
            workflows: [
                "patient check-in and registration",
                "insurance verification",
                "appointment scheduling",
                "billing and claims"
            ],
            dataTypes: {
                vendor_name: ["McKesson", "Cardinal Health", "Henry Schein", "Medline"],
                product: ["Medical Supplies", "Pharmaceuticals", "Lab Equipment", "PPE"]
            }
        },
        retail: {
            name: "Retail Store",
            context: "retail store and point of sale",
            vendors: "wholesalers, merchandise suppliers, shipping carriers",
            workflows: [
                "point of sale transactions",
                "inventory management",
                "purchase order creation",
                "returns processing"
            ],
            dataTypes: {
                vendor_name: ["Amazon Wholesale", "Alibaba", "Costco Business", "Grainger"],
                product: ["Electronics", "Apparel", "Home Goods", "Seasonal Items"]
            }
        },
        manufacturing: {
            name: "Manufacturing",
            context: "manufacturing and production",
            vendors: "raw material suppliers, parts vendors, equipment manufacturers",
            workflows: [
                "production scheduling",
                "materials requisition",
                "quality control tracking",
                "work order management"
            ],
            dataTypes: {
                vendor_name: ["Fastenal", "MSC Industrial", "Grainger", "McMaster-Carr"],
                product: ["Raw Materials", "Components", "Fasteners", "Tooling"]
            }
        },
        finance: {
            name: "Finance / Banking",
            context: "financial services and banking",
            vendors: "clearing houses, correspondent banks, financial data providers",
            workflows: [
                "wire transfer processing",
                "account reconciliation",
                "loan application review",
                "compliance reporting"
            ],
            dataTypes: {
                vendor_name: ["Bloomberg", "Reuters", "FIS", "Fiserv"],
                product: ["Wire Services", "Data Feeds", "Processing Services"]
            }
        },
        logistics: {
            name: "Logistics / Shipping",
            context: "logistics and freight shipping",
            vendors: "carriers, freight forwarders, customs brokers",
            workflows: [
                "shipment booking",
                "freight tracking",
                "customs documentation",
                "delivery scheduling"
            ],
            dataTypes: {
                vendor_name: ["FedEx", "UPS", "DHL", "Maersk", "C.H. Robinson"],
                product: ["LTL Freight", "FTL Freight", "Air Freight", "Ocean Freight"]
            }
        },
        hospitality: {
            name: "Hospitality / Hotel",
            context: "hotel and hospitality management",
            vendors: "linen suppliers, amenity providers, maintenance services",
            workflows: [
                "guest check-in and checkout",
                "room reservation management",
                "housekeeping scheduling",
                "billing and folio management"
            ],
            dataTypes: {
                vendor_name: ["Sysco", "Ecolab", "Cintas", "HD Supply"],
                product: ["Linens", "Amenities", "Cleaning Supplies", "F&B Items"]
            }
        },
        legal: {
            name: "Legal Services",
            context: "law firm and legal services",
            vendors: "court filing services, legal research providers, process servers",
            workflows: [
                "case file management",
                "time and billing entry",
                "document filing",
                "client invoice generation"
            ],
            dataTypes: {
                vendor_name: ["LexisNexis", "Westlaw", "Clio", "MyCase"],
                product: ["Research Services", "Filing Services", "eDiscovery"]
            }
        },
        construction: {
            name: "Construction",
            context: "construction and contracting",
            vendors: "building material suppliers, equipment rental, subcontractors",
            workflows: [
                "project bid management",
                "material ordering",
                "subcontractor payments",
                "job costing"
            ],
            dataTypes: {
                vendor_name: ["Home Depot Pro", "Ferguson", "Graybar", "United Rentals"],
                product: ["Lumber", "Electrical", "Plumbing", "Heavy Equipment"]
            }
        },
        education: {
            name: "Education",
            context: "educational institution and school administration",
            vendors: "textbook publishers, educational suppliers, technology vendors",
            workflows: [
                "student enrollment",
                "course registration",
                "grade management",
                "tuition billing"
            ],
            dataTypes: {
                vendor_name: ["Pearson", "McGraw-Hill", "Scholastic", "CDW Education"],
                product: ["Textbooks", "Lab Supplies", "Technology", "Furniture"]
            }
        }
    },
    
    // Software aesthetic presets - describe the UI style
    style: {
        dos: {
            name: "DOS Terminal (1980s)",
            description: "text-based interface with monospace font, green or amber text on black background, command-line navigation",
            uiElements: "text menus, function key shortcuts (F1-F12), ASCII borders, blinking cursor",
            colors: "green (#00ff00) or amber (#ffaa00) on black, high contrast",
            fonts: "monospace, all caps, 80x25 character display"
        },
        win31: {
            name: "Windows 3.1 (Early 1990s)",
            description: "gray windows with raised/sunken 3D effects, Program Manager style, MDI interface",
            uiElements: "thick window borders, small icons, dropdown menus, modal dialogs, checkered backgrounds",
            colors: "gray gradients, teal highlights, white backgrounds, 16-color palette",
            fonts: "MS Sans Serif, System font, bitmap fonts"
        },
        win95: {
            name: "Windows 95/98",
            description: "Start menu, taskbar, classic Windows look with 3D button effects",
            uiElements: "beveled buttons, status bars, toolbars with small icons, tabbed dialogs",
            colors: "gray (#c0c0c0), navy blue title bars, 256 colors",
            fonts: "Tahoma, MS Sans Serif, small bitmap fonts"
        },
        win2k: {
            name: "Windows 2000/XP",
            description: "more refined Windows look with Luna theme (XP) or Professional (2000)",
            uiElements: "gradient title bars, larger icons, grouped toolbar buttons, tree views",
            colors: "blue/silver/olive themes (XP), gray professional (2000)",
            fonts: "Tahoma, Segoe UI, ClearType fonts"
        },
        sap: {
            name: "SAP/ERP Classic",
            description: "enterprise resource planning interface with dense data grids and transaction codes",
            uiElements: "data grids with many columns, transaction code input, menu bars, status indicators, tab strips",
            colors: "gray backgrounds, blue headers, yellow/green/red status indicators",
            fonts: "SAP Icons, small system fonts, data-dense layouts"
        },
        office: {
            name: "Microsoft Office Style",
            description: "ribbon interface or classic menu bar, Office-like document interface",
            uiElements: "ribbon tabs, quick access toolbar, backstage view, document canvas, panels",
            colors: "blue accent, white canvas, subtle gray chrome",
            fonts: "Segoe UI, Calibri, clean modern fonts"
        },
        web2000: {
            name: "Web 2000s",
            description: "early web application style with tables, frames, and basic HTML forms",
            uiElements: "table-based layouts, blue links, form inputs with default styling, iframes",
            colors: "white backgrounds, blue (#0000ff) links, gray form elements",
            fonts: "Arial, Verdana, Times New Roman, default browser fonts"
        },
        modern: {
            name: "Modern Web App",
            description: "contemporary SaaS application with clean design and responsive layout",
            uiElements: "cards, modals, toast notifications, search bars, avatar menus, breadcrumbs",
            colors: "brand colors, white/light gray backgrounds, subtle shadows",
            fonts: "Inter, Roboto, SF Pro, system fonts"
        },
        material: {
            name: "Material Design",
            description: "Google Material Design language with elevation and motion",
            uiElements: "floating action buttons, app bars, navigation drawers, chips, snackbars",
            colors: "primary/secondary colors, 500 series base, elevation shadows",
            fonts: "Roboto, Product Sans, consistent spacing (8dp grid)"
        },
        terminal: {
            name: "Terminal/CLI App",
            description: "modern terminal user interface with ncurses-style layout",
            uiElements: "bordered panels, progress bars, selection lists, keyboard navigation",
            colors: "dark background, bright syntax colors, ANSI 256 palette",
            fonts: "Fira Code, JetBrains Mono, modern monospace with ligatures"
        }
    },
    
    // Workflow type presets - describe what actions happen
    workflow: {
        payment: {
            name: "Payment Processing",
            steps: [
                "Login to payment system",
                "Search for vendor or payee",
                "View outstanding invoices",
                "Select invoices to pay",
                "Enter payment amount",
                "Select payment method (ACH/Wire/Card)",
                "Review payment details",
                "Authorize and submit payment",
                "Print or save confirmation"
            ]
        },
        inventory: {
            name: "Inventory Management",
            steps: [
                "Login to inventory system",
                "Navigate to inventory module",
                "Search for item or scan barcode",
                "View current stock levels",
                "Adjust quantity (receive/transfer/adjust)",
                "Enter adjustment reason",
                "Update item location",
                "Save changes and print report"
            ]
        },
        customer: {
            name: "Customer Management",
            steps: [
                "Login to CRM system",
                "Search for customer by name or ID",
                "View customer profile",
                "Update contact information",
                "Review account history",
                "Add notes or interactions",
                "Process customer request",
                "Save changes"
            ]
        },
        order: {
            name: "Order Entry",
            steps: [
                "Login to order system",
                "Create new order",
                "Select customer account",
                "Add line items from catalog",
                "Apply discounts or pricing rules",
                "Select shipping method",
                "Review order totals",
                "Submit order",
                "Print order confirmation"
            ]
        },
        invoice: {
            name: "Invoicing",
            steps: [
                "Login to billing system",
                "Search for customer",
                "Create new invoice",
                "Add products/services as line items",
                "Apply taxes and discounts",
                "Set payment terms",
                "Preview invoice",
                "Send invoice to customer",
                "Record in accounting"
            ]
        },
        hr: {
            name: "HR / Employee Management",
            steps: [
                "Login to HR system",
                "Search for employee",
                "View employee record",
                "Update personal information",
                "Review time and attendance",
                "Process leave request",
                "Update benefits enrollment",
                "Generate HR report"
            ]
        },
        report: {
            name: "Reporting",
            steps: [
                "Login to reporting system",
                "Select report type",
                "Set date range parameters",
                "Choose data filters",
                "Run report",
                "Review results",
                "Export to Excel/PDF",
                "Save or email report"
            ]
        },
        scheduling: {
            name: "Scheduling",
            steps: [
                "Login to scheduling system",
                "View calendar/schedule",
                "Select date and time slot",
                "Search for resource or person",
                "Create new appointment",
                "Add details and notes",
                "Set reminders",
                "Confirm and save"
            ]
        }
    }
};

/**
 * Build a prompt from selected presets
 */
function buildPromptFromPresets(business, style, workflow) {
    const businessPreset = PRESETS.business[business];
    const stylePreset = PRESETS.style[style];
    const workflowPreset = PRESETS.workflow[workflow];
    
    if (!businessPreset || !stylePreset || !workflowPreset) {
        return "";
    }
    
    const steps = workflowPreset.steps.join(", ");
    
    return `Create a ${workflowPreset.name.toLowerCase()} workflow for a ${businessPreset.context} business.

Software Style: ${stylePreset.name}
- UI: ${stylePreset.description}
- Elements: ${stylePreset.uiElements}
- Colors: ${stylePreset.colors}
- Fonts: ${stylePreset.fonts}

Workflow Steps: ${steps}

Business Context:
- Industry: ${businessPreset.name}
- Typical vendors: ${businessPreset.vendors}
- Common workflows: ${businessPreset.workflows.join(", ")}`;
}

// Export for use in renderer
window.PRESETS = PRESETS;
window.buildPromptFromPresets = buildPromptFromPresets;
