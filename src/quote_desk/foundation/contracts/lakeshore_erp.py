"""Contract for the Lakeshore Electric ERP (fictional).

Every line here is something the customer told us after we showed them the
profile of their raw data. Nothing comes from how the synthetic data was
generated: e.g. we know `jobs.status` has four values because profiling found
them, and what each one means because the customer explained it.
"""

from quote_desk.foundation.contract import (
    Contract,
    Dataset,
    Filter,
    ForeignKey,
    Identity,
    Outliers,
    Table,
    Units,
)

# Columns that together describe what a product *is*. Two part numbers with the
# same values here are the same product. (Customer: "part numbers changed when
# we migrated systems; the configuration is what matters.")
CONFIG_COLUMNS = [
    "product_family",
    "kva", "primary_v", "secondary_v", "phase", "winding", "k_factor", "enclosure", "efficiency",
    "size", "gauge", "finish", "nema_rating",
    "amps", "voltage", "circuits", "main_device", "bus_material", "mounting",
]  # fmt: skip

CONTRACT = Contract(
    source="lakeshore_erp",
    tables=[
        Table(
            "customers",
            primary_key=["customer_id"],
            types={
                "customer_id": "str",
                "name": "str",
                "segment": "category",
                "country": "category",
                "region": "category",
                "email_domain": "str",
                "contact_name": "str",
                "contact_email": "str",
                "payment_terms": "category",
            },  # fmt: skip
            description="Customer master: one row per customer account.",
        ),
        Table(
            "items",
            primary_key=["part_number"],
            types={
                "part_number": "str",
                "item_type": "category",
                "description": "str",
                "product_family": "category",
                "kva": "float",
                "primary_v": "int",
                "secondary_v": "category",
                "phase": "int",
                "winding": "category",
                "k_factor": "int",
                "enclosure": "category",
                "efficiency": "category",
                "size": "category",
                "gauge": "int",
                "finish": "category",
                "nema_rating": "category",
                "amps": "int",
                "voltage": "category",
                "circuits": "int",
                "main_device": "category",
                "bus_material": "category",
                "mounting": "category",
                "uom": "category",
                "std_cost": "float",
            },  # fmt: skip
            allowed_values={"item_type": {"finished", "component"}},
            identity=Identity(CONFIG_COLUMNS, usage_table="jobs", usage_column="part_number"),
            description="Item master: finished products and purchased components.",
        ),
        Table(
            "boms",
            primary_key=["parent_part", "line_no"],
            types={
                "parent_part": "str",
                "line_no": "int",
                "component_part": "str",
                "qty": "float",
                "uom": "category",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("parent_part", "items", "part_number"),
                ForeignKey("component_part", "items", "part_number"),
            ],
            # Customer: "BOM quantities are entered in kg, but some clerks use pounds."
            units=Units(
                "qty", "uom", {"kg": ("kg", 1.0), "lb": ("kg", 0.45359237), "ea": ("ea", 1.0)}
            ),
            description="Bill of materials: component quantities per unit of a product.",
        ),
        Table(
            "routings",
            primary_key=["part_number", "op_seq"],
            types={
                "part_number": "str",
                "op_seq": "int",
                "operation": "category",
                "work_center": "str",
                "labor_hours": "float",
                "machine_hours": "float",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("part_number", "items", "part_number"),
                ForeignKey("work_center", "work_centers", "wc_id"),
            ],
            description="Manufacturing steps and standard hours per unit.",
        ),
        Table(
            "jobs",
            primary_key=["job_id"],
            types={
                "job_id": "str",
                "customer_id": "str",
                "part_number": "str",
                "quantity": "int",
                "quote_date": "date",
                "requested_ship_date": "date",
                "order_date": "date",
                "promised_ship_date": "date",
                "ship_date": "date",
                "quoted_unit_price": "float",
                "status": "category",
                "actual_material_cost": "float",
                "actual_labor_cost": "float",
                "actual_unit_cost": "float",
                "notes": "str",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("customer_id", "customers", "customer_id"),
                ForeignKey("part_number", "items", "part_number"),
            ],
            allowed_values={"status": {"won", "lost", "quote", "cancelled"}},
            description="Quote and order history (quotes and orders share this table).",
        ),
        Table(
            "commodity_prices",
            primary_key=["month", "metal"],
            types={
                "month": "str",
                "metal": "category",
                "usd_per_kg": "float",
                "source": "category",
            },
            description="Monthly metal price index used by purchasing.",
        ),
        Table(
            "open_quotes",
            primary_key=["quote_id"],
            types={
                "quote_id": "str",
                "customer_id": "str",
                "part_number": "str",
                "quantity": "int",
                "quote_date": "date",
                "valid_until": "date",
                "est_unit_cost": "float",
                "quoted_unit_price": "float",
                "price_basis": "category",
                "status": "category",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("customer_id", "customers", "customer_id"),
                ForeignKey("part_number", "items", "part_number"),
            ],
            description="Quotes sent and awaiting the customer's answer.",
        ),
        Table(
            "inventory",
            primary_key=["part_number", "location"],
            types={
                "part_number": "str",
                "location": "category",
                "on_hand_qty": "int",
                "uom": "category",
                "last_count_date": "date",
            },  # fmt: skip
            foreign_keys=[ForeignKey("part_number", "items", "part_number")],
            description="Stock on hand per component and location.",
        ),
        Table(
            "suppliers",
            primary_key=["supplier_id"],
            types={
                "supplier_id": "str",
                "name": "str",
                "country": "category",
                "payment_terms": "category",
            },  # fmt: skip
            description="Supplier master: one row per supplier account.",
        ),
        Table(
            "supplier_items",
            primary_key=["supplier_id", "part_number"],
            types={
                "supplier_id": "str",
                "part_number": "str",
                "std_lead_days": "int",
                "preferred": "int",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("supplier_id", "suppliers", "supplier_id"),
                ForeignKey("part_number", "items", "part_number"),
            ],
            description="Approved vendor list: who sells which component, at what quoted lead.",
        ),
        Table(
            "purchase_orders",
            primary_key=["po_number"],
            types={
                "po_number": "str",
                "supplier_id": "str",
                "part_number": "str",
                "job_id": "str",
                "qty": "float",
                "uom": "category",
                "unit_price": "float",
                "order_date": "date",
                "promised_date": "date",
                "revised_date": "date",
                "received_date": "date",
            },  # fmt: skip
            foreign_keys=[
                ForeignKey("supplier_id", "suppliers", "supplier_id"),
                ForeignKey("part_number", "items", "part_number"),
                ForeignKey("job_id", "jobs", "job_id"),
            ],
            # Customer: "one PO line per component per order. A blank received date means
            # the goods are not in yet. A revised date is only there when the supplier
            # warned us; plenty of them are just late without a word."
            description="Purchase-order lines, received and open (blank received date).",
        ),
        Table(
            "work_centers",
            primary_key=["wc_id"],
            types={
                "wc_id": "str",
                "name": "str",
                "weekly_hours": "float",
                "overtime_cap_hours": "float",
            },  # fmt: skip
            description="Work centers with their regular weekly hours and overtime cap.",
        ),
    ],
    datasets=[
        Dataset(
            "cost_history",
            base_table="jobs",
            joins=[("items", "part_number"), ("customers", "customer_id")],
            # Customer: "Only won orders were built, so only they have real costs.
            # 'quote' rows are the quote record kept next to an order; 'cancelled'
            # jobs only booked part of their cost before they stopped."
            filters=[
                Filter(
                    "status",
                    keep={"won"},
                    reason="only won orders were built and have complete actual costs",
                )
            ],
            # Customer: "Compare a job with other jobs for the same product; if there
            # are too few, with products of the same family and size."
            outliers=Outliers(
                column="actual_unit_cost",
                group_levels=[
                    ["part_number"],
                    ["product_family", "kva", "winding"],
                    ["product_family", "size", "gauge"],
                    # Customer: "a panelboard's cost is mostly its breakers: compare by
                    # amps, circuits and voltage" (audit 4c B2: amps + bus flagged 10%).
                    ["product_family", "amps", "circuits", "voltage"],
                    ["product_family", "circuits", "voltage"],
                    # Too few of that exact size and material: same family and size only,
                    # never the whole family for a size-driven product (Step 4c: 1000 kVA
                    # units fell back to the family median and looked 6x too dear).
                    ["product_family", "kva"],
                    ["product_family", "circuits"],
                    ["product_family"],
                ],
            ),
            description="Won jobs with their product configuration and customer: "
            "what the cost model trains on.",
        )
    ],
)
