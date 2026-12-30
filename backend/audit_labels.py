"""Readable names for the change log — tables and fields, taken from the
dictionary (extracted tables and significations.xlsx, tabs table / field).
A field missing here is shown by its code."""

TABLES = {'rpl': 'Replacement', 'alt': 'Alternative', 'lsl': 'Lost sale', 'pfm': 'Price file layout','pkh': 'Picking list', 'pkl': 'Picking line','rpt': 'Reports','bsu': 'Brand x supplier',
 'coa': 'Cost allocation',
 'cfg': 'Settings',
 'cnh': 'Stock count',
 'cnl': 'Count line',
 'cns': 'Count sheet',
 'cod': 'Codebook',
 'cur': 'Currency',
 'cva': 'Cost corrections',
 'inh': 'Invoice header',
 'inl': 'Invoice line',
 'loc': 'Location',
 'log': 'Change log',
 'mvh': 'Goods movement header',
 'mvl': 'Goods movement line',
 'orh': 'Order header',
 'orl': 'Order line',
 'par': 'Parts information',
 'prc': 'Pricing rules',
 'prm': 'Permission',
 'psu': 'Part x supplier',
 'res': 'Parts restock',
 'seq': 'Numbering',
 'ses': 'Session',
 'stk': 'Parts stock',
 'trd': 'Third party',
 'ulo': 'User x location',
 'usr': 'User'}

FIELDS = {'alt': {'a': 'Part', 'b': 'Alternative', 'ftwo': 'Both ways', 'note': 'Note'},
 'lsl': {'dlost': 'Lost on', 'loc': 'Warehouse', 'own': 'Company', 'sku': 'Part', 'ask': 'Asked for', 'qty': 'Qty',
         'trd': 'Customer', 'rsn': 'Reason', 'note': 'Note', 'src': 'From', 'orl': 'Order line', 'price': 'Unit price',
         'cur': 'Currency'},
 'pfm': {'trd': 'Supplier', 'map': 'Columns', 'hrow': 'Header row', 'cur': 'Currency', 'tolp': 'Price change tolerance %',
         'fnew': 'Create new parts', 'upd': 'Last used'},
 'rpl': {'old': 'Part replaced', 'new': 'Replaced by', 'typ': 'Type 1 one-way / 2 two-way', 'dfrom': 'Replaced since', 'rsn': 'Reason', 'dend': 'Closed at', 'uend': 'Closed by'},
 'pkh': {'stat': 'Status', 'mvh': 'Delivery', 'dprt': 'Printed at'},
 'rpt': {'code': 'Code', 'name': 'Report name', 'des': 'Description', 'src': 'Data source', 'def': 'Definition', 'fstd': 'Standard', 'fshr': 'Shared'},
 'bsu': {'brd': 'Brand',
         'fdef': 'Default supplier',
         'id': 'Technical key',
         'loc': 'Warehouse',
         'trd': 'The supplier'},
 'coa': {'amt': 'Amount allocated, in the receipt currency',
         'id': 'Technical key',
         'inl': 'Cost invoice line',
         'mvl': 'Receipt line the cost is charged to'},
 'cfg': {'key': 'Setting name', 'val': 'Setting value'},
 'cnh': {'cre': 'Who created it',
         'dcut': 'Cut-off',
         'dpost': 'Posted / cancelled at',
         'fbook': 'Book qty printed on the sheets',
         'flt': 'What was selected, in words',
         'fzero': 'Lines at 0 included',
         'id': 'Technical key',
         'note': 'Free comment',
         'num': 'Count number',
         'sort': 'Sheet order BIN / SKU',
         'stat': 'OPEN / POSTED / CANCELLED',
         'sts': 'Stock statuses counted, e.g. OK,DM,QT,BL',
         'tolp': 'Recount when the variance is over this % of the bo',
         'tolv': '... or over this value',
         'type': 'L legal inventory / Q quick count',
         'upost': 'Who posted / cancelled it'},
 'cnl': {'bin': 'Bin',
         'bqty': 'Book qty at dref',
         'cnh': 'The count',
         'cns': 'The sheet',
         'cqt1': 'First count',
         'cqt2': 'Recount',
         'dcnt': 'Last count entered at',
         'dref': 'When bqty was taken',
         'fadd': 'Found during the count, added to the sheet',
         'id': 'Technical key',
         'line': 'Line number within the count',
         'loc': 'Location',
         'mvl': 'Movement line the variance was posted on',
         'own': 'Owner of the stock',
         'rsn': 'Variance reason',
         'sku': 'Part',
         'sts': 'Stock status counted',
         'ucnt': 'Who entered it',
         'val': 'Unit cost at dref'},
 'cns': {'cnh': 'The count',
         'dprt': 'First printed at',
         'id': 'Technical key',
         'loc': 'Location counted on this sheet',
         'sht': 'Sheet number within the count',
         'team': 'Who counts it'},
 'cod': {'code': 'Code value',
         'des': 'Description / reminder',
         'dom': 'List',
         'fact': 'Active',
         'flog': 'Logic code',
         'id': 'Technical key',
         'name': 'Label shown in the software',
         'num': 'Number',
         'ref': 'Text',
         'sort': 'Display order in lists'},
 'cur': {'code': 'ISO currency code',
         'ddat': 'Date the rate was last set',
         'fbase': 'Base currency',
         'name': 'Currency name',
         'rate': 'Rate to the base currency',
         'sym': 'Symbol printed on documents'},
 'cva': {'amt': 'Correction amount',
         'ddoc': 'Date posted',
         'dlv': 'Delivery line corrected',
         'id': 'Technical key',
         'note': 'Why',
         'rcv': 'Receipt line whose costs changed'},
 'inh': {'amt': 'Total amount',
         'mst': 'Three-way match M / B / A',
         'mvar': 'Price variance vs PO',
         'mrsn': 'Why it was approved',
         'musr': 'Approved by',
         'mdat': 'Approved at',
         'cre': 'Created by',
         'cur': 'Currency',
         'dcre': 'Created at, date + time',
         'ddoc': 'Invoice date',
         'ddue': 'Due date',
         'dpay': 'Payment date',
         'fpay': 'Paid',
         'id': 'Technical key',
         'note': 'Free comment',
         'num': 'Document number',
         'orh': 'CU / CC',
         'own': 'Our company being invoiced',
         'pref': 'Payment reference',
         'pusr': 'Who ticked it paid',
         'rate': 'CI',
         'ref': 'Their invoice number',
         'rmv': 'CC',
         'src': 'CC',
         'trd': 'Supplier, service provider or customer',
         'type': 'Invoice type SI / CN / CI / CU / CC'},
 'inl': {'amt': 'Line amount',
         'ctype': 'Cost type',
         'disc': 'CU / CC',
         'id': 'Technical key',
         'inh': 'Invoice',
         'line': 'Line number',
         'ltyp': 'CU / CC',
         'mvl': 'Movement line invoiced',
         'orl': 'CU / CC',
         'price': 'Unit price',
         'qty': 'Quantity',
         'sku': 'Part reference',
         'txt': 'CU / CC',
         'vrat': 'CU / CC'},
 'loc': {'code': 'Location code within the third party',
         'cur': 'Currency',
         'fpick': 'Uses picking', 'full': 'Full code = trd.code + loc.code',
         'id': 'Technical key',
         'name': 'Location name',
         'trd': 'Third party owning the location',
         'type': 'Location type'},
 'mvh': {'cnh': 'Stock count that posted this movement',
         'cre': 'Created by',
         'dcre': 'Created at, date + time',
         'ddoc': 'Movement date',
         'dest': 'TR',
         'deta': 'RS in transit',
         'id': 'Technical key = movement number',
         'lnk': 'EX',
         'loc': 'Location',
         'note': 'Reason / comment',
         'num': 'Document number',
         'rate': 'Exchange rate used',
         'rret': 'RC',
         'trd': 'Supplier or customer',
         'type': 'Movement type'},
 'mvl': {'bin': 'Bin',
         'bin2': 'TR',
         'cadj': 'RS',
         'fcan': 'Cancelled',
         'finv': 'Invoice-ready',
         'id': 'Technical key',
         'line': 'Line number',
         'mvh': 'Movement',
         'orl': 'Order line',
         'qty': 'Quantity',
         'sku': 'Part reference',
         'src': 'Arrival',
         'sts': 'Stock status the line puts stock into / takes it f',
         'sts2': 'TR',
         'val': 'Unit cost'},
 'orh': {'cre': 'Created by',
         'cref': 'Customer own order reference',
         'cur': 'Currency',
         'dcre': 'Created at, date + time',
         'dcrea': 'Date created',
         'dsent': 'Date sent',
         'dval': 'QO: valid until',
         'fovr': 'Sent below the supplier minimum order value on pur',
         'id': 'Technical key = order number',
         'loc': 'QO/SO: warehouse it ships from',
         'note': 'Free comment',
         'num': 'Document number',
         'own': 'Own company',
         'src': 'SO: the quotation it came from',
         'stat': 'Status',
         'trd': 'Third party',
         'type': 'Order type',
         'vreg': 'QO/SO: customer VAT regime when created'},
 'orl': {'dexp': 'Expected date',
         'disc': 'Line discount %',
         'dneed': 'Need date',
         'dpct': 'D: % of the document',
         'fee': 'F: fee type',
         'fhold': 'On hold',
         'fshrt': 'Closed short',
         'hold': 'Reason for the hold',
         'id': 'Technical key',
         'line': 'Line number',
         'loc': 'Delivery location',
         'ltyp': 'Line type',
         'orh': 'Order',
         'pfac': 'PO: stock units in one purchase unit',
         'pprc': 'PO: price per purchase unit',
         'price': 'Unit price',
         'puni': 'PO: purchase unit when not the stock unit',
         'qty': 'Quantity',
         'sku': 'Part reference',
         'txt': 'F / D / T: description or text',
         'vcod': 'VAT class used',
         'vrat': 'VAT rate applied %'},
 'par': {'brd': 'Brand',
         'ctg': 'Category',
         'des': 'Description',
         'dsrc': 'Default source (BM)',
         'lprc': 'Fixed list price',
         'lvl': 'ABC level',
         'name': 'Name',
         'ptyp': 'Part type',
         'sku': 'Part reference',
         'sku2': 'Secondary SKU',
         'uni': 'Unit',
         'vcls': 'VAT class'},
 'prc': {'base': 'Base',
         'brd': 'Brand',
         'coef': 'Coefficient',
         'ctg': 'Category',
         'id': 'Technical key',
         'lvl': 'ABC level',
         'note': 'Free comment',
         'ptyp': 'Part type B / M'},
 'prm': {'dom': 'Area', 'id': 'Technical key', 'lvl': 'Level', 'usr': 'User or profile'},
 'psu': {'cur': 'Currency of the price',
         'fdef': 'Default supplier for this part',
         'id': 'Technical key',
         'lead': 'Lead time in days for this part',
         'moq': 'Minimum order quantity from this supplier',
         'mult': 'Order multiple',
         'pfac': 'Stock units in one purchase unit',
         'price': 'Purchase price',
         'puni': 'Purchase unit',
         'ref': 'Supplier part reference',
         'sku': 'Part reference',
         'trd': 'Supplier'},
 'res': {'id': 'Technical key',
         'loc': 'Location',
         'par1': 'Parameter 1',
         'par2': 'Parameter 2',
         'par3': 'Parameter 3',
         'par4': 'Parameter 4',
         'par5': 'Parameter 5',
         'par6': 'Parameter 6',
         'par7': 'Parameter 7',
         'par8': 'Parameter 8',
         'res': 'Restock rule',
         'sku': 'Part reference'},
 'seq': {'dkey': 'Date part in use right now',
         'doc': 'Document type',
         'dpat': 'Date part: empty',
         'name': 'Document name, for the settings screen',
         'nxt': 'Next counter to hand out',
         'pref': 'Prefix',
         'sep': 'Separator between date part and counter',
         'wid': 'Counter width'},
 'ses': {'addr': 'Address signed in from',
         'dcre': 'Signed in at',
         'dlast': 'Last seen at',
         'id': 'Technical key',
         'tok': 'Session token',
         'usr': 'User'},
 'stk': {'bin': 'Where the part is located in the warehouse',
         'dcnt': 'Last counted',
         'dti': 'Last date in',
         'dto': 'Last date out',
         'id': 'Technical key',
         'loc': 'Location where the stock sits',
         'own': 'Owning company',
         'qty': 'Quantity',
         'sku': 'Part reference',
         'sts': 'Stock status',
         'val': 'Value of 1 part'},
 'trd': {'cmon': 'Supplier coefficient window',
         'code': 'Third party code',
         'coef': 'Landed-cost coefficient',
         'cst': 'Customer status G / O / R',
         'cstd': 'When the status was set',
         'cstr': 'Why the status was set',
         'cstu': 'Who set the status',
         'disc': 'Customer default discount %',
         'fact': 'Active',
         'id': 'Technical key',
         'lead': 'Default lead time in days',
         'mail': 'Email',
         'minv': 'Minimum order value',
         'name': 'Third party name',
         'pday': 'Customer payment terms',
         'role': 'Roles',
         'vatn': 'VAT number',
         'vreg': 'VAT regime DOM / EU / EXP'},
 'ulo': {'loc': 'Location', 'usr': 'User'},
 'usr': {'code': 'User code',
         'dloc': 'Home location',
         'dlog': 'Last sign-in',
         'fact': 'Active',
         'fchg': 'Must change password at next sign-in',
         'fprf': 'This row is a profile',
         'id': 'Technical key',
         'mail': 'Email',
         'name': 'First name',
         'nres': 'Rows per search',
         'own': 'Company they work for',
         'prf': 'Profile this person follows',
         'pwd': 'Password hash',
         'surn': 'Surname',
         'thm': 'Colour theme'}}


# The full third party (4.7): labels come from its field list.
def _spec_labels():
    import partyspec
    TABLES.setdefault("ctc", "Contact")
    TABLES.setdefault("dcs", "Document settings")
    TABLES.setdefault("ddp", "Buffer profile")
    FIELDS.setdefault("ddp", {}).update({"name": "Name", "ltf": "Lead time factor %", "vf": "Variability factor %",
                                         "occ": "Order cycle (days)", "sl": "Service level %"})
    FIELDS.setdefault("orh", {}).update({"dprt": "Printed at (picking)", "mvh": "Delivery (picking)"})
    FIELDS.setdefault("cod", {}).update({"sdef": "Default supplier", "ssec": "Other suppliers (ids)"})
    FIELDS.setdefault("usr", {}).update({"locs": "Locations (ids)"})
    FIELDS.setdefault("orl", {}).update({"src": "Sales order line (picking)", "bin": "Bin (picking)", "qpk": "Qty picked"})
    # 4.9 kits
    FIELDS.setdefault("par", {}).update({"kprt": "Kit printing", "kprc": "Kit pricing", "kmake": "Kit made (manufacturing order)"})
    FIELDS.setdefault("orl", {}).update({"kit": "Kit line it belongs to", "kx": "Extra on the kit (I included / C charged)",
                                         "kflat": "Kit flat rate", "kprt": "Kit printing", "lab": "Labour type (kit labour)"})
    FIELDS.setdefault("lab", {}).update({"srate": "Selling rate / hour"})
    # 4.9 projects
    TABLES.setdefault("prj", "Project")
    FIELDS.setdefault("prj", {}).update({"num": "Project number", "name": "Name", "trd": "Customer", "stat": "Status",
                                         "est": "Estimated cost", "dstart": "Planned start", "dend": "Planned end",
                                         "note": "Note", "cre": "Created by", "dcre": "Created at", "dclo": "Closed at"})
    FIELDS.setdefault("orl", {}).update({"prj": "Project"})
    FIELDS.setdefault("orh", {}).update({"prj": "Project (MO)"})
    FIELDS.setdefault("mvh", {}).update({"fitv": "Intervention", "tech": "Technician", "lab": "Technician labour type"})
    FIELDS.setdefault("mvl", {}).update({"hrs": "Hours worked"})
    TABLES.setdefault("opt", "Part option")
    FIELDS.setdefault("opt", {}).update({"sku": "Part", "code": "Code", "name": "Name", "freq": "Required", "sort": "Order",
                                         "grp": "Group", "fsku": "In the part number", "fname": "In the name",
                                         "fswp": "Can be changed on a finished one", "wmin": "Minutes to change it"})
    TABLES.setdefault("opv", "Option choice")
    FIELDS.setdefault("opv", {}).update({"opt": "Option", "code": "Code", "name": "Name", "price": "Price added",
                                         "fdef": "Default", "fact": "Offered", "sort": "Order", "nogo": "Does not go with",
                                         "note": "Note", "wks": "Extra weeks", "swa": "Colour dot", "pics": "Pictures", "moves": "Picture moves"})
    FIELDS.setdefault("par", {}).update({"wmon": "Warranty (months)"})
    TABLES.setdefault("wsj", "Workshop job")
    FIELDS.setdefault("wsj", {}).update({"num": "Number", "stat": "Status", "trd": "Customer", "loc": "Workshop", "sku": "Bike", "snum": "Serial number",
                                         "bike": "Bike", "fault": "Fault", "work": "Work done", "dplan": "Planned", "mech": "Mechanic", "din": "On the stand",
                                         "ddone": "Finished", "dout": "Collected", "so": "Sales order"})
    TABLES.setdefault("wcl", "Warranty claim")
    FIELDS.setdefault("wcl", {}).update({"num": "Number", "stat": "Status", "trd": "Supplier", "sku": "Part", "qty": "Quantity", "snum": "Serial number",
                                         "apart": "Asked, part", "alab": "Asked, labour", "rpart": "Given, part", "rlab": "Given, labour", "rqty": "Given, pieces",
                                         "rval": "Value of the pieces", "mvh": "Movement", "cn": "Credit note", "ref": "Their reference", "rsn": "Reason", "dsent": "Sent", "dres": "Answered"})
    TABLES.setdefault("psp", "Part spec")
    FIELDS.setdefault("psp", {}).update({"sku": "Part", "line": "Line", "act": "Kind", "spc": "Spec", "val": "Value"})
    TABLES.setdefault("opl", "Option part")
    FIELDS.setdefault("opl", {}).update({"opv": "Choice", "line": "Line", "act": "Change", "sku": "Part", "old": "Instead of",
                                         "qty": "Quantity", "opr": "Operation", "wth": "Only with"})
    FIELDS.setdefault("par", {}).update({"mdl": "Model", "opts": "Options chosen", "optp": "Options price", "fweb": "On the website",
                                         "wwks": "Weeks to deliver", "wpic": "Website picture"})
    FIELDS.setdefault("orl", {}).update({"opts": "Options chosen"})
    TABLES.setdefault("bom", "Bill of materials")
    FIELDS.setdefault("bom", {}).update({"sku": "Part made", "rev": "Revision", "stat": "Status", "dfrom": "Valid from",
                                         "dto": "Valid to", "qty": "Batch quantity", "note": "Note",
                                         "drel": "Released at", "urel": "Released by"})
    TABLES.setdefault("bml", "Bill of materials line")
    FIELDS.setdefault("bml", {}).update({"bom": "Bill of materials", "line": "Line", "sku": "Component",
                                         "qty": "Quantity", "scrap": "Scrap %", "fphan": "Phantom",
                                         "fbfl": "Backflush", "opr": "Operation", "note": "Note"})
    TABLES.setdefault("ccn", "Cost centre")
    FIELDS.setdefault("ccn", {}).update({"code": "Code", "name": "Name", "loc": "Location", "nmach": "Machines",
                                         "hshift": "Hours a shift", "nshift": "Shifts", "days": "Working days",
                                         "eff": "Efficiency %", "rate": "Machine rate / hour", "fact": "Active", "note": "Note"})
    TABLES.setdefault("lab", "Labour type")
    FIELDS.setdefault("lab", {}).update({"code": "Code", "name": "Name", "rate": "Rate / hour", "npeop": "People",
                                         "hday": "Hours a day", "days": "Working days", "eff": "Efficiency %",
                                         "fact": "Active", "note": "Note"})
    TABLES.setdefault("cal", "Working calendar")
    FIELDS.setdefault("cal", {}).update({"dfrom": "From", "dto": "To", "ccn": "Cost centre", "lab": "Labour type",
                                          "hours": "Hours", "note": "Note"})
    TABLES.setdefault("rtg", "Routing")
    FIELDS.setdefault("rtg", {}).update({"sku": "Part made", "rev": "Revision", "stat": "Status", "dfrom": "Valid from",
                                         "dto": "Valid to", "note": "Note", "drel": "Released at", "urel": "Released by"})
    TABLES.setdefault("rto", "Routing operation")
    FIELDS.setdefault("rto", {}).update({"opr": "Operation", "name": "Name", "ccn": "Cost centre", "setup": "Setup hours",
                                         "run": "Run hours / unit", "wait": "Wait days", "note": "Note"})
    TABLES.setdefault("rtl", "Operation labour")
    FIELDS.setdefault("rtl", {}).update({"lab": "Labour type", "npeop": "People", "setup": "Setup hours",
                                         "run": "Run hours / unit"})
    FIELDS.setdefault("orh", {}).update({"msku": "Part made", "mqty": "Quantity to make", "mbom": "Bill of materials",
                                         "mrtg": "Routing", "mstart": "Start", "mdue": "Due", "morl": "Sales order line",
                                         "pmat": "Planned materials", "pmach": "Planned machine", "plab": "Planned labour",
                                         "mvar": "Variance at close", "mclo": "Closed at",
                                         "sws": "Swap: taken from", "swn": "Swap: serial number", "swm": "Swap: minutes"})
    FIELDS.setdefault("orl", {}).update({"opr": "Operation", "fbfl": "Backflush", "goes": "Goes with line"})
    FIELDS.setdefault("par", {}).update({"trk": "Traceability (lot / serial)"})
    TABLES.setdefault("sops", "S&OP scenario")
    FIELDS.setdefault("sops", {}).update({"name": "Name", "note": "Note", "fbase": "Official plan", "src": "Copied from"})
    TABLES.setdefault("sopv", "S&OP plan")
    FIELDS.setdefault("sopv", {}).update({"sops": "Scenario", "fam": "Family", "ym": "Month", "dem": "Demand plan",
                                          "sup": "Supply plan", "note": "Note"})
    TABLES.setdefault("sopd", "S&OP decision")
    FIELDS.setdefault("sopd", {}).update({"ym": "Review", "sops": "Scenario", "fam": "Family", "txt": "Decision",
                                          "owner": "Owner", "due": "Due", "stat": "Status", "dclo": "Closed at"})
    TABLES.setdefault("ddf", "Demand adjustment factor")
    FIELDS.setdefault("ddf", {}).update({"sku": "Part", "loc": "Location", "dfrom": "From", "dto": "To",
                                         "fac": "Factor %", "note": "Note"})
    # 4.9 equipment rentals
    FIELDS.setdefault("ccn", {}).update({"frent": "Rented equipment"})
    TABLES.setdefault("rnt", "Equipment rental")
    FIELDS.setdefault("rnt", {}).update({"num": "Rental number", "own": "Own company", "loc": "Plant", "ccn": "Equipment",
                                         "sup": "Rented from", "dfrom": "From", "dto": "Until", "dbook": "Booked until",
                                         "hday": "Hours a day", "drate": "Day rate", "dret": "Returned (last day)",
                                         "stat": "Status", "po": "Purchase order", "xrsn": "Extension reason",
                                         "xmo": "Extra days charged to", "xnote": "Settlement note", "note": "Note",
                                         "dset": "Settled at", "uset": "Settled by", "dep": "Department"})
    FIELDS.setdefault("orl", {}).update({"rnt": "Equipment rental", "rmo": "Rental extra charged to (MO)"})
    # 4.9 departments
    TABLES.setdefault("dep", "Department")
    FIELDS.setdefault("dep", {}).update({"own": "Own company", "code": "Code", "name": "Name", "fact": "Active", "note": "Note"})
    for t in ("usr", "orh", "orl", "mvh", "mvl", "inh", "inl"):
        FIELDS.setdefault(t, {}).update({"dep": "Home department" if t == "usr" else "Department"})
    FIELDS.setdefault("trd", {}).update({"dreq": "Department required on documents"})
    TABLES.setdefault("att", "Document / attachment")
    FIELDS.setdefault("att", {}).update({"area": "Area", "akey": "Belongs to", "path": "File", "name": "File name",
                                         "size": "Size", "mime": "Type", "kind": "Added / issued / archived",
                                         "dtyp": "Document type", "num": "Document number", "sha": "Fingerprint",
                                         "usr": "By", "note": "Note"})
    for tbl, fields in (("trd", partyspec.TRD_FIELDS), ("loc", partyspec.LOC_FIELDS), ("ctc", partyspec.CTC_FIELDS)):
        d = FIELDS.setdefault(tbl, {})
        for key, label, *_ in fields:
            d.setdefault(key, label)
    FIELDS.setdefault("ctc", {}).update({"trd": "Third party"})
    FIELDS.setdefault("dcs", {}).update({"dtyp": "Document", "own": "Own company", "lang": "Language",
                                         "titl": "Title", "head": "Text above the lines", "foot": "Footer",
                                         "term": "Terms and conditions",
                                         "msub": "Email subject", "mbod": "Email text"})

    # 5.1 the ERPNext connector
    TABLES.setdefault("erm", "ERPNext name")
    FIELDS.setdefault("erm", {}).update({"kind": "What (company / cost centre / account / department)", "own": "Own company",
                                         "code": "Freyja code", "ext": "ERPNext name"})
    FIELDS.setdefault("trd", {}).update({"erpc": "ERPNext customer", "erps": "ERPNext supplier", "mrg": "Merged into"})
    FIELDS.setdefault("inh", {}).update({"perp": "Ticked paid by ERPNext", "vat": "VAT on their invoice",
                                         "vatc": "VAT calculated"})


_spec_labels()
