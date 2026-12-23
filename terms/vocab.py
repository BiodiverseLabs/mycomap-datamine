"""The terms DataMine uses for what was sampled and where, and the words that lead to each.

Rules are tried in order. Each one removes the words it matched, so "leaf litter" becomes litter
and not leaf. Order therefore matters: put the more specific wording first.
"""
import re

# term: (group, ontology term with the closest meaning or None, what it covers)
MATERIALS = {
    "soil": ("Soil and sediment", "ENVO:00001998", "Soil of any depth, including organic layers, peat, potting mix and biocrust"),
    "rhizosphere soil": ("Soil and sediment", "ENVO:00005801", "Soil on or right around roots"),
    "root and soil": ("Soil and sediment", None, "Roots pooled with the soil around them"),
    "sediment": ("Soil and sediment", "ENVO:00002007", "Bottom of a lake, stream, marsh or sea"),
    "root": ("Living plant", "PO:0009005", "Roots, root tips, nodules and mycorrhizas"),
    "leaf": ("Living plant", "PO:0025034", "Leaves, needles and fronds, surface or inside"),
    "stem or bark": ("Living plant", None, "Stems, shoots, branches, bark, buds and sap"),
    "flower": ("Living plant", None, "Flowers, nectar, silks and seed heads"),
    "pollen": ("Living plant", None, "Pollen, including bee provisions"),
    "fruit": ("Living plant", "PO:0009001", "Fruit and fruit surfaces"),
    "seed": ("Living plant", None, "Seeds, grain and nuts"),
    "plant, part unstated": ("Living plant", None, "Whole plants, several parts together, or a part not named"),
    "moss or lichen": ("Living plant", None, "Bryophytes and lichens"),
    "algae": ("Living plant", None, "Seaweeds and other algae"),
    "wood": ("Wood and litter", "ENVO:00002040", "Wood, living or not stated"),
    "dead wood": ("Wood and litter", None, "Logs, stumps, woody debris and decaying wood"),
    "litter": ("Wood and litter", "ENVO:01000628", "Fallen or decomposing plant material"),
    "gut or feces": ("Animal or human", None, "Gut contents, gut tissue, feces and rumen"),
    "skin or hair": ("Animal or human", None, "Skin, wounds, hair, fur and feathers"),
    "mouth": ("Animal or human", "UBERON:0000165", "Saliva, plaque and other mouth samples"),
    "airway": ("Animal or human", None, "Nose, throat, sputum and lung"),
    "other body site": ("Animal or human", None, "Milk, blood, urogenital, eye, ear and internal tissue"),
    "whole animal": ("Animal or human", None, "Whole small animals, mostly insects, ticks and nematodes"),
    "coral or sponge": ("Animal or human", None, "Coral, sponge and similar tissue"),
    "animal, part unstated": ("Animal or human", None, "Animal or human sample whose body part is not named, or several together"),
    "nest or hive": ("Animal or human", None, "Nest material, hives and ant fungus gardens"),
    "manure or compost": ("Food, feed and waste", None, "Manure, poultry litter, compost and digestate"),
    "food, drink or feed": ("Food, feed and waste", None, "Food, fermentations, silage and animal diets"),
    "wastewater or sludge": ("Food, feed and waste", None, "Sewage, sludge and reactors that treat waste"),
    "air": ("Air and surfaces", "ENVO:00002005", "Outdoor or indoor air and its filters"),
    "dust or surface": ("Air and surfaces", None, "Dust, and swabs of indoor or built surfaces"),
    "water": ("Water, snow and ice", "ENVO:00002006", "Fresh, brackish or sea water, rain and stemflow"),
    "snow or ice": ("Water, snow and ice", None, "Snow, ice and glacier surfaces"),
    "biofilm or mat": ("Water, snow and ice", "ENVO:01000156", "Biofilm, periphyton and microbial mats"),
    "fungus": ("Fungus", None, "Fruiting bodies, mycelium and cultures"),
    "rock or mineral": ("Other", None, "Rock, stone, concrete and mineral surfaces"),
}

HABITATS = {
    "forest": ("ENVO:01001243", "Forests of any kind, including tree plantations"),
    "woodland or savanna": ("ENVO:01001245", "Open woodland and savanna"),
    "shrubland": ("ENVO:01000176", "Chaparral, sagebrush, heath and scrub"),
    "grassland": ("ENVO:01001206", "Prairie, meadow, pasture and rangeland"),
    "desert": ("ENVO:01001780", "Desert and other arid land"),
    "tundra or alpine": ("ENVO:01001370", "Tundra, alpine land, permafrost and glaciers"),
    "wetland": ("ENVO:01001209", "Bogs, fens, marshes, swamps and mangroves"),
    "freshwater": ("ENVO:00000873", "Lakes, rivers, streams, springs and groundwater"),
    "marine or coastal": ("ENVO:00000447", "Sea, reefs, estuaries, beaches, dunes and seagrass beds"),
    "farmland": ("ENVO:01001244", "Crop fields, orchards, vineyards, nurseries and farms"),
    "urban or garden": (None, "Towns, parks, lawns, gardens, campuses and roadsides"),
    "indoor": (None, "Homes, hospitals, offices and other buildings"),
    "greenhouse or laboratory": (None, "Greenhouses, growth chambers, pots, microcosms and cultures"),
    "mine or industrial": (None, "Mines, tailings, oil sites, landfills and waste treatment"),
    "cave": (None, "Caves and other underground spaces"),
    "human or animal body": (None, "The sample is of a person or animal, and no outside habitat is recorded"),
}
# An abstract often mentions these in passing, so only a title or the sample's own record counts for them.
NOT_FROM_ABSTRACT = {"greenhouse or laboratory", "indoor", "urban or garden", "mine or industrial", "cave", "freshwater", "marine or coastal", "desert"}
PLANT_ORGANS = {"root", "leaf", "stem or bark", "flower", "fruit", "seed", "pollen"}
ANIMAL = {t for t, v in MATERIALS.items() if v[0] == "Animal or human"}

# Words that contain a rule's word but mean something else. Replaced before the rules run.
_MASK = r"""
root[- ]?knot(?: nematodes?)?|root[- ]rot|root[- ]lesion|crown rot|white rot|brown rot|soft rot|heart rot|leaf rust|leaf spot|leaf blight|leaf[- ]?cutt(?:er|ing)
|soil[- ]?(?:health|borne|type|fertility|moisture|quality|series|texture|water content|warming|ph|depth|pathogen\w*|amendment\w*|microb\w*)
|oilseed|oil seed|seed (?:treat\w*|coat\w*|orchard|zone|source|dressing|lot)|grain size|leaf area|leaf wetness|stem rust|stem cell\w*
|fruit fl(?:y|ies)|bark beetles?|wood[- ]?bor\w+|woodchuck|wood ?rats?|wood frogs?|wood duck|wood thrush|woodpecker
|air[- ]temperature|air[- ]?dr\w+|water[- ](?:potential|content|stress|deficit|use|holding|treatment|addition|regime|availability)|reduced water|added water|control water|well[- ]watered
|human impact|human disturb\w*|human activit\w*|flower mound|leaf mold|sand hills?|sandhills? crane|rock springs|rocky mountains?|hot springs? national
|ice age|sea level|gut check|head lettuce|milk ?weeds?|milk ?vetch|blood ?root|skin of (?=fruit|grape|apple)|corn ear|house (?:finch|sparrow|mouse|mice|fl(?:y|ies))|lake forest|wake forest
|forest service|forest products|marsh wren|swamp milkweed|desert museum|river ?bank grape|river birch|sea ?oats|beach ?grass(?= host)|water ?melons?|water hyacinth|air ?plants?|silk ?worms?
|fossil fuel|food web\w*|food security|food source|plant[- ](?:available|soil feedback\w*|growth|pathogen\w*|height|diversity|community|communities|richness)|plant sciences?|soil science\w*|crop sciences?
|garden (?:grove|city)|park(?:ing| city)|college station|coral (?:gables|springs)|salt lake city|great lakes|lake (?:county|city)|bay area|oil palm(?! plantation)|canola oil|street tree|spring wheat|wheatgrass
|granite mountains?|limestone county|savannah river|dry ?land (?:wheat|farm\w*|crop\w*|cotton|corn|agricultur\w+)|cave-?in-?rock|cave-?n-?rock|finger lakes
|agricultural (?:research|experiment\w*|field) (?:cent(?:er|re)|stations?|lab\w*)|(?:research|field) labs?|riparian|industrial hemp|semi[- ]?arid|hemp industry|canadian prairies|prairie provinces|sample type|arch(?:a)?eological silk|silk (?:samples?|textiles?|fabrics?)|grain ?belt|(?:gulf|central|north\w*|south\w*|east\w*|west\w*|pacific|atlantic|california) coasts?(?= of|$|[,.;)]| \(|(?: \w+){0,3}$)|river valleys?|treatment plants?|(?:mosaic|transitional|natural|sparse|herbaceous) vegetation|dry ?land agriculture and plantations|water[- ]?damaged?|water districts?|water flow(?: paths?)?|holiday[- ]beach|bat-\d\w*|dung-ds\w*|\d+ fish in samples?|others are from (?:micro|meso) ?cosms?|seedling establishment|fresh ?weight|dry ?weight|body (?:size|weight|condition)|head blight|take[- ]all
"""
MASK_MATERIAL_ONLY = re.compile(r"\b(?:cloud forests?|rain ?forests?|under ?story vegetation|(?:crop|drive) rows?|(?:im)?mature timber|mushroom (?=casing)|morels? (?=cultivat|farm)|biochar(?= .*soil))\b", re.I)
# Named places. "Baskins Creek" and "Yosemite National Park" say where a sample is from, not that it is water or a town park.
PLACE_NAME = re.compile(r"\b(?:[A-Z][\w'-]+ )+(?:National |State |Provincial |County |Regional |City )*(?:Creek|Lakes?|River|Ponds?|Bay|Springs?|Reservoir|Aquifer|Watershed|Park|Parkway|Road|Rd|Street|St|Ave|Avenue|Ranch|Canyon|Mountains?|National Forests?|Reserve|(?<!New York )[Cc]ity|County|Town|Township|Village|District|Prefecture)\\b(?! (?:[Bb]iome|[Ww]ater|[Ss]ediment))".replace("\\\\", "\\"))
MASK = re.compile(r"\b(?:" + _MASK.replace("\n", "") + r")\b", re.I)


def _rules(rows):
    return [(term, re.compile(rf"\b(?:{pattern})\b", re.I)) for term, pattern in rows]


_SOILS = r"(?:bulk |rhizosphere |rhizospheric |surrounding |adhering )?soils?"
MATERIAL_RULES = _rules([
    ("root and soil", rf"roots?(?: systems?| tips?| tissues?| samples?)? ?(?:and|with|plus|\+|/|&|,) ?(?:the |associated |their )?(?:{_SOILS}|rhizospher\w+(?: soils?)?)"
                      rf"|(?:{_SOILS}|rhizosphere) ?(?:and|with|plus|\+|/|&) ?(?:fine |plant )?roots?|root[- ]associated soils? and roots?"),
    ("rhizosphere soil", r"root[- ](?:affected |zone |surface )?(?:soils?|sediments?)(?! (?:and|with) roots?)|rhi(?:osphere|zopshere|zospere|zoshere|zosheric|zopheric)|r(?:izo|hyzo)spher\w+|rihzosoheric|ecto ?rhizospher\w+|rhizos?ph?h?er\w*(?: (?:soils?|environment))?|rhizoshpere|rhizo ?soils?|rhizoplanes?|hyphospher\w+|root[- ]?zone(?: soils?)?|root[- ](?:associated|adhering|attached) soils?|rhizosheaths?|rhizo"),
    ("manure or compost", r"(?:poultry|chicken|broiler|cattle|turkey) litter|manures?|slurry|composts?|compost\w+|vermicompost|digestate"),
    ("soil", r"compost[- ]amended soils?|peat ?moss|potting (?:mix\w*|soils?|media|medium)|(?:soil )?biocrusts?|soil crusts?|biological soil crusts?|litter[- ]amended soils?"),
    ("litter", r"(?:(?:leaf|leaves|plant|needle|stem|root|wood|bark|surface|terrestrial|aquatic|foliar|forest|grass|pine|oak|sterile|standing) )*litter(?:bags?| bags?| layers?| fall)?|litterfall|duff|forest floor(?: material)?"
               r"|(?:decompos\w+|decay\w+|senesced|senescent|dead|fallen) (?:\w+ )?(?:leaf|leaves|needles?|roots?|plant\w*|grass\w*|straw|tissue\w*)|(?:crop|plant|corn|maize|wheat|rice|soybean|cotton|sugar ?cane|tobacco|day \d+) (?:residues?|stover|debris|detritus)|stover|straw|detritus|mulch|oi horizon|leaf packs?"),
    ("dead wood", r"dead ?wood|coarse woody (?:debris|material)|woody debris|cwd|(?:decay\w*|rott\w+|dead|decompos\w+) (?:\w+ )?(?:wood\w*|logs?|branch\w*|stumps?|twigs?|sticks?|bark)|wood (?:decay|rot|decomposition)|logs?|snags?|stumps?|wood ?chips?|sawdust|wood blocks?|wood stakes?|wood baits?"),
    ("fungus", r"sporocarps?|fruit(?:ing)?[- ]?bod(?:y|ies)|basidiocarps?|basidiomes?|ascocarps?|ascomata|mushrooms?(?! (?:house|farm|compost))|conks?|truffles?|myceli\w+|hyphae|necromass|sclerotia|fungal (?:cultures?|isolates?|strains?|tissue|spores?)|spore suspensions?|pure cultures?|fungus|fungi[- ]associated environment|rhizomorphs?|arbuscular mycorrhizal spores?"),
    ("nest or hive", r"(?:ant |fungus |leaf ?cutter )*fung(?:us|al) gardens?|gardens? chambers?|nest(?:s| material| of \w+)?|hives?|honeycombs?|combs?|bee ?bread|burrows?|brood cells?|royal jelly"),
    ("food, drink or feed", r"ferment(?:ed|ing) (?:grains?|leaves|leaf|fruits?|olives|vegetables?|roots?|seeds?|beans?)"),
    ("pollen", r"pollen(?: provisions?| loads?| balls?| grains?)?|provisions?"),
    ("moss or lichen", r"moss(?:es)?|bryophytes?|sphagnum(?! (?:bog|peat))|lichens?|liverworts?|thall(?:us|i)"),
    ("root", r"(?:ecto|endo|arbuscular )?mycorrhiza\w*(?: root ?tips?)?|(?:fine |feeder |lateral |coarse |tap ?|primary |nodal |crown |seminal |woody |absorptive )*roots?(?: tips?| systems?| matter| tissues?| endospheres?| interiors?| segments?| fragments?| nodules?| samples?)?|rootlets?|root ?tips?|nodules?|rhizomes?|endorhiz\w+|tubers?|corms?|velamen|ectomycorrhiza\w*|emf tips?|bulbs?|radix|rhizoma"),
    ("leaf", r"cigar (?:tobacco|wrappers?|fillers?)|(?:flag |sun |shade |mature |young |vascular |cauline )*lea(?:f|ves)(?: tissues?| blades?| surfaces?| interiors?| discs?| punch\w*| samples?| endosphere| epiphyt\w*| endophyt\w*)?|leaflets?|needles?|fronds?|foliage|foliar(?: \w+)?|phyllospher\w+|phylloplanes?|phyllomes?|blades?|petioles?|pitchers?(?: fluid)?|cladodes?"),
    ("flower", r"(?:flower|floral|sunflower) ?(?:heads?|buds?|tissues?|nectar|parts?)?|flowers|nectar|inflorescences?|stigmas?|petals?|anthers?|corn silks?|silks?|styles?(?= tissue)|spikes?|spikelets?|panicles?|catkins?|blossoms?|anthospher\w+|glumes?"),
    ("seed", r"seeds?(?: coats?| tissues?| surfaces?)?|kernels?|grains?|acorns?|nuts?|spermospher\w+|caryops[ie]s|seed ?pods?|cones?|embryos?|(?:wheat|corn|maize|rice) ears?"),
    ("fruit", r"fruits?(?: surfaces?| peels?| skins?| tissues?)?|olives|fructus|berr(?:y|ies)|grape (?:berr\w+|clusters?|skins?)|grapes?(?! ?vines?)|peels?|calyx|carpospher\w+|drupes?|pericarps?|apples?(?= (?:surface|epiderm|peel|flesh|tissue))|pods?"),
    ("stem or bark", r"stems?(?!flow)(?: tissues?| endospheres?)?|barks?|branch(?:es)?|twigs?|shoots?(?: axis| tissues?)?|cordons?|canes?|trunks?|stalks?|bud ?woods?|cambium|phloem|culms?|vines? tissue|buds?|crowns?(?= tissue)|bole|plant axis|graft unions?|cankers?|galls?|sap|phloem|sarment|corks?"),
    ("wood", r"(?:inner|outer)[- ]?wood|wood(?:y tissues?| cores?| tissues?| samples?)?|sap ?woods?(?: tissues?)?|heart ?woods?|xylem(?: sap)?|tree cores?|increment cores?|lumber|timber"),
    ("algae", r"algae?|macro ?algae?|kelps?|sea ?weeds?|phytoplankton|cyanobacterial bloom|diatoms?"),
    ("whole animal", r"whole[- ](?:body|bodies|bees?|insects?|fl(?:y|ies)|ticks?|mosquito(?:es)?|animals?|organisms?|beetles?|ants?|nematodes?|worms?|larvae?|specimens?)|carcass(?:es)?|cadavers?|exoskeletons?|scn cysts?|cysts?|abdomens?|thorax|larvae?|pupae?|nymphs?|caterpillars?|earth ?worms?|adult (?:female|male|bee|beetle|insect|tick)s?"),
    ("gut or feces", r"(?:fore|mid|hind|insect |human |whole |bee |\w+ )?guts?(?: contents?| tissues?| lumen| microbio\w+)?|f(?:a?e)ces|f(?:a?e)cal(?: \w+)?|f(?:o)eces|feaces|fecel|luminal contents?|mucosal lavage|stools?|intestin\w+(?: contents?| tract)?|c(?:a?e)cal(?: \w+)?|c(?:a?e)cum|rumen|ruminal|colon(?:ic)?|ileum|ileal|jejun\w+|duoden\w+|digesta|digestive(?: tract\w*| system)?|alimentary \w+|rect(?:al|um)(?: swabs?)?|scats?|gastr\w+(?: tract)?|stomach|droppings?|meconium|cloaca\w*|frass|excreta|guano|dung|honeydew|bowel|mycangi\w+|gizzards?|crop contents?|fecal ?pellets?|pellets?(?= from)"),
    ("mouth", r"oral(?:ly)?(?: cavity| swabs?| rinse| wash)?|saliva\w*|mouths?|buccal|tongues?|dental|plaque|tooth|teeth|\w*gingiva\w*|periodont\w+|dentures?|root canals?|caries"),
    ("airway", r"lungs?|sput(?:um|a)|nasal\w*|naso\w+|broncho?\w*|sino?nasal|sinus\w*|pharyn\w+|nares|trachea\w*|airways?|respiratory(?: tract)?|bal(?: fluid)?|balf|nostrils?|throats?|oropharyn\w+|nose"),
    ("other body site", r"(?:human |breast |mother'?s? )milk|milk(?! ?powder)|blood|plasma|serum|tumou?rs?|livers?|brains?|kidneys?|spleens?|placentas?|amnio\w+|eyes?|cornea\w*|conjunctiv\w+|ocular|ear canals?|ears?(?= (?:swab|canal))|(?:cervico)?vagin\w*|cervi\w+|urine|urinary|urethra\w*|bladders?|penile|prepu\w+|uter\w+|mammary|udders?|teats?|lymph\w*|muscles?|ovar(?:y|ies)|gonads?|hemolymph|tissue biops\w+|biops\w+"),
    ("skin or hair", r"(?:\w+ )?skins?(?: swabs?| surfaces?| scrapings?)?|cutaneous|wounds?|ulcers?|feet|foot(?: pads?)?|scalps?|hairs?|fur|feathers?|plumage|sebum|axilla\w*|toe ?webs?|toenails?|nails?|forearms?|foreheads?|cheeks?|antecubital(?: fossa)?|popliteal(?: fossa)?|groin|dander|carapaces?|epidermis swabs?|wing membranes?|wing swabs?|muzzle|dermal|diaper\w*"),
    ("coral or sponge", r"corals?(?! (?:reefs?|gables|sea))(?: tissues?| mucus| skeletons?| fragments?| clips?)?|sponges?|gorgonians?|sea fans?|anemones?|porites(?: \w+)?"),
    ("wastewater or sludge", r"waste ?waters?|sewage|sludges?|biosolids|bioreactors?|effluents?|produced water|septic\w*|bioretention columns?"),
    ("food, drink or feed", r"foods?(?: products?)?|cheeses?|sour ?doughs?|dough|breads?|wines?|musts?(?= (?:sample|ferment)|$)|grape musts?|juices?|beers?|kombucha|kefir|kimchi|sauerkraut|tempeh|miso|ferment\w*|silages?|haylages?|(?:fish |rodent |mouse )?feeds?(?! ?lot)|diets?(?! ?\d)|flours?|ciders?|dairy products?|chocolate|coffee beans?|honey(?! ?bees?| ?dew| ?comb| ?crisp| ?locust| ?suckle)|vinasses?|kimchee|koji|meat|sausages?|baker'?s yeast|\w*daqu|\w*jiuqu|xiaoqu|zao ?pei|jiu ?pei|vinegar(?: pei)?|baijiu|liquors?|(?:pit|cellar) muds?|douchi|soy sauce|soy ?bean paste|\w*paocai|scoby|starter cultures?|fermented grains?|grape musts?|vinifications?|doenjang|meju|nuruk|makgeolli|sake|grape marc|pu[- ]?erh?(?: tea)?"),
    ("dust or surface", r"desks?(?: \w+)?|(?:\w+ )?dusts?(?: samples?)?|vacuum\w*|hvac(?: \w+)?|keyboards?|floors?(?: swabs?| surfaces?)?|door ?(?:knobs?|handles?|trims?|frames?)|counter ?tops?|surface swabs?|swabs? of surfaces?|(?:built|indoor|hospital|equipment|touch|bathroom|kitchen|environmental|object|domestic|dustbin|high[- ]touch|fabric) surfaces?|wall ?(?:paper|board)|dry ?wall|carpets?|sinks?|drains?|showers?|mattress\w*|pillows?|anthropogenic environmental material|conveyor \w+|equipment \w+|tray|air conditioners?"),
    ("snow or ice", r"snow\w*|ice(?: cores?)?|glacier\w*|glacial (?:ice|surface)|cryoconite|firn"),
    ("sediment", r"(?<=-)sed(?=-[a-z]\b)|(?:marine |lake |river |stream |marsh |salt marsh |coastal |pond |freshwater |estuarine )*sediments?|muds?|benthic|lake ?beds?"),
    ("biofilm or mat", r"bio ?films?|microbial mats?(?:/biofilms?)?|periphyton|epilithon|algal mats?"),
    ("soil", r"(?:\w+ )?sub ?soils?|top ?soils?|soils?|(?:mineral|organic|soil|a|b|o|h|oa|oe|e|c) horizons?|horizons?|humus|peats?|loams?|loamy|clay|sands?|permafrost|tailings|turface|earth|regolith|ultisols?|mollisols?|alfisols?|spodosols?|histosols?|andisols?|oxisols?|cambi(?:sols?|soils?)|podzols?|phaeozems?|chernozems?|kastanozems?|ferralsols?|luvisols?|(?:albe|reti|kando|verti|calci|gley|fluvi|acri|lepto|areno|rego|umbri|stagno|anthro|niti|plano|lixi|ferro|chromo|dermo|sodo)(?:lu[vw]i)?sols?|solonchaks?|solonetz|aridisols?|entisols?|inceptisols?|latosols?|(?:macro|micro)[- ]?aggregates?|soil[a-f]|bulksoils?|growing (?:media|medium|substrate)|vermiculite|perlite|solum"),
    ("air", r"(?:outdoor |indoor |ambient |humid |liquid )*air(?: filters?| samples?| particulates?)?|(?:bio|atmospheric )?aerosols?|bioaerosols?|atmospher\w+|airborne(?: \w+)?|spore traps?|particulate matter|pm ?(?:2[ .]?5|10)|aerial fung\w+|haze|smog"),
    ("water", r"(?:\d{8}[- ]?)?(?:surf ?wat|wat ?photz)|filter-0\.\d+|(?:sea|fresh|ground|rain|storm|drinking|tap|surface|river|lake|stream|ocean|reef|marine|sterile|pond|bog|pore) ?waters?|waters?|rain|precipitation samples?|stem ?flow|through ?fall|fog|cloud ?water|brines?|plankton"),
    ("rock or mineral", r"rocks?|stones?|concrete|bricks?|marble|endolith\w*|speleothems?|hydroxyapatite|biotite|basalt|granite|limestone|coal|biochar"),
    ("plant, part unstated", r"plants?(?: (?:tissues?|matter|materials?|samples?|parts?|associated))*(?:[- ]associated(?: \w+)?)?|seedlings?|saplings?|endophyt\w+|epiphyt\w+|vegetation|vegetative tissues?|crops?|trees?|turf ?grass\w*|grass(?:es)?|herbs?|organ(?:ic)? tissues?|cuttings?|above ?ground biomass|callus|plantlets?|sprouts?|hay|vine|liana|herbari(?:um|a)(?: \w+)?"),
    ("animal, part unstated", r"insects?|bees?|beetles?|mosquito(?:es)?|ticks?|ants?|fl(?:y|ies)|aphids?|weevils?|wasps?|termites?|nematodes?|animal[- ](?:associated|tissue)\w*(?: \w+)?|animals?|host[- ]associated|human[- ]associated(?: \w+)?|human microbiome|spiders?|butterfl(?:y|ies)|moths?|mites?|fish|frogs?|salamanders?|snakes?|birds?|bats?|mice|mouse|patients?"),
])

HABITAT_RULES = _rules([
    ("greenhouse or laboratory", r"green ?houses?|glass ?houses?|growth (?:chambers?|rooms?|cabinets?|facility)|labs?(?! coat)|laborator(?:y|ies)|micro ?cosms?|meso ?cosms?|in vitro|in planta culture|pots?(?= (?:cultures?|experiments?|studies|study))|pot ?cultures?|potted(?: plants?)?|plant pots?|potting \w+|agricultural potting mixture|controlled[- ]environments?(?: \w+)?|hydroponics?|cultur\w+ (?:units?|environments?)|axenic|agar|bioreactors?|common gardens? in (?:pots|greenhouse)|aquari(?:um|a)|shade ?house|incubat(?:ion|ed)|phytotron|vivarium|animal facility|rhizotrons?|growth study|(?:planting|single|plastic) pots?|pot trials?|^pots?$|poly ?tunnels?|(?:climate|climatic) chambers?|biotron"),
    ("indoor", r"indoors?|(?:mushroom |ware|packing )houses?|house ?holds?|houses?|homes?(?! range)|hospitals?|clinic\w*|buildings?|classrooms?|offices?|kitchens?|bathrooms?|rest ?rooms?|dormitor(?:y|ies)|nicu|space ?station|iss|basements?|hvac|daycares?|schools?|dwellings?|apartments?|museums?|factor(?:y|ies)|bakery|winery|wineries|brewer(?:y|ies)|dairy (?:plant|facility)|food processing \w+|built environments?|conveyor \w+|poultry house|barns?|cellars?|archives?(?= room)|libraries|subways?|metro stations?"),
    ("grassland", r"(?:sub)?alpine (?:\w+ )?(?:meadows?|steppes?|grass ?lands?|pastures?|range ?lands?)"),
    ("tundra or alpine", r"(?:arctic|antarctic|polar) deserts?"),
    ("wetland", r"salt ?marsh(?:es)?|(?:salt |brackish |freshwater |tidal |coastal )*marsh(?:es|land)?|(?:forested |constructed |coastal |flooded )*wetlands?|bogs?|fens?|(?:mangrove |forested |cypress |bald cypress )?swamps?(?: forests?)?|peat ?lands?|muskegs?|mangroves?(?: \w+)?|(?:forested )?peat(?:y)?(?: soils?)?|everglades|flooded grasslands?|playas?|vernal pools?|sphagnum(?: \w+)?|thermokarst(?! lake)"),
    ("woodland or savanna", r"cerrado|miombo|dehesas?|montados?|(?:oak |pine |conifer |temperate |tropical |subtropical |mediterranean |pinyon[- ]juniper |open )*(?:woodlands?|savannas?|savannahs?|barrens?)(?: (?:biome|ecosystem|soils?|areas?))?"),
    ("tundra or alpine", r"tundra|alpine|arctic(?! char)|permafrost|glaci\w+|polar(?: desert)?|nival|snow ?beds?|antarctic\w*"),
    ("shrubland", r"shrub ?(?:land)?s?|shrub[- ]?steppe|chaparral|(?:coastal |desert |sage )?scrub(?:lands?)?|sage ?brush(?: steppe)?|heath(?:land)?s?|matorral|garrigue|maquis|macchia|fynbos|karoo|caatinga|kwongan"),
    ("grassland", r"(?:agricultural |desert |semi[- ]?arid |arid |alpine |subalpine |wet |mountain |montane )*(?:grass ?lands?|prairies?|meadows?|pastures?(?: ?lands?)?|steppes?|range ?lands?|ranch(?:es)?|hay ?fields?|old[- ]?fields?|serpentine|switchgrass (?:plots?|fields?|stands?))"),
    ("farmland", r"(?:ginseng|tea|fruit|vegetable|herb) gardens?|(?:cultivation|planting) (?:areas?|bases?|sites?)|fallow(?:s|ed)?|piggery|piggeries|agricultur\w+(?: \w+)?|agro ?ecosystems?|agronom\w+(?: \w+)?|crop ?lands?|cropping(?: systems?)?|crops?(?: fields?| rotations?)?|farm(?:s|land|ed|ing)?(?: \w+)?|orchards?|vineyards?|arable(?: \w+)?|(?:corn|maize|soybean|soy|wheat|cotton|rice|potato|tomato|canola|alfalfa|sorghum|sugar ?cane|barley|strawberry|vegetable|tobacco|hemp|lettuce|cranberry|blueberry|peanut|production|cultivated|tilled|commercial|grower|farmer)(?: \w+)? (?:fields?|plots?|beds?|bogs?|patch(?:es)?|paddy|paddies)|cultivated (?:soils?|environments?|lands?)|paddy(?: \w+)?|(?:tree )?nurser(?:y|ies)|(?:coffee|cacao|banana|tea|citrus|rubber|orange|olive|walnut|pecan|almond|oil palm) (?:plantations?|groves?)|no[- ]?till\w*|tillage|(?:feed|cattle) ?lots?|dairy(?: farms?)?|swine|apiar(?:y|ies)|hop ?yards?|agro ?forest\w*"),
    ("forest", r"amazon(?:ia)? biome|(?:beech|spruce|pine|oak) (?:age class|selection system|unmanaged)(?: \w+)*|(?:temperate |tropical |boreal |coniferous |deciduous |mixed |rain ?|cloud |experimental |evergreen |hardwood |pine |oak |spruce |beech |aspen |fir |dry |moist |lowland |montane |subalpine |urban )*(?:forests?|forested|afforest\w+|reforest\w+|deforest\w+)(?: (?:biome|ecosystem|soils?|floors?|stands?|understor(?:y|ies)|areas?))?|rainforests?|taiga|boreal|under ?stor(?:y|ies)|(?:tree |pine |eucalyptus |poplar |planted )?plantations?|(?:pine|oak|spruce|aspen|beech|maple|fir|hemlock|birch|redwood|hardwood|conifer|douglas[- ]fir|sequoia|larch|poplar|eucalyptus|white|old[- ]growth|second[- ]growth|mature|clearcut|clear[- ]cut|unlogged|logged)(?: \w+)? (?:stands?|groves?)|clear[- ]?cuts?|canopy|timberland|hardwoods|jungle"),
    ("marine or coastal", r"(?:\w+ )?coral reefs?|reefs?(?: water)?|marine(?: \w+)?|oceans?(?:ic)?|sea ?water|sea(?= (?:surface|floor|bed))|coastal (?:water|sea|ocean|sediment)\w*|inter ?tidal(?: \w+)?|sub ?tidal|estuar\w+|beach(?:es)?|sea ?grass(?: \w+)?|eel ?grass(?: \w+)?|salt ?water|brackish(?: \w+)?|neritic|pelagic|(?:deep|abyssal) sea|hydrothermal vents?|harbou?rs?(?= (?:water|sediment|sample|of)|$)|lagoons?|fjords?|coastal dunes?|sand dunes?|dunes?|low tide \w+|rocky shore|coasts?|coastal (?:areas?|biome)|^seas?$|salt ?pans?|salterns?"),
    ("freshwater", r"fresh ?water(?: \w+)?|lakes?(?: beds?| waters?)?|rivers?(?:ine)?(?: \w+)?|streams?(?: \w+)?|ponds?|creeks?|reservoirs?|(?:hot |cold |thermal )springs?|ground ?water|aquifers?|headwaters?|drinking water|tap water|irrigation water"),
    ("cave", r"caves?|caverns?|mine ?shafts?|lava tubes?|hibernacul\w+"),
    ("mine or industrial", r"mines?(?: \w+)?|mining(?! (?:\w+ )?(?:halophyt\w*|microb\w*|fung\w*|the|for|of|novel|genes?|data|rhizobacteria))|tailings?|oil ?(?:fields?|sands?|spills?|refiner\w+)|refiner(?:y|ies)|landfills?|waste ?water(?: \w+)?|sewage|sludge|brown ?fields?|industrial(?: \w+)?|petroleum|hydrocarbon\w*(?: \w+)?|reclam\w+(?: \w+)?|smelters?|creosote|superfund|acid mine drainage|produced water"),
    ("urban or garden", r"(?:urban|city|cities|suburban|metropolitan|residential|municipal)(?: \w+)?|parks?(?! range)|(?:common |botanical |community |home |experimental |research )?(?<!fungus )(?<!fungal )gardens?(?! workers?)|lawns?|campus|green ?(?:spaces?|roofs?|infrastructure)|golf(?: courses?)?|turf ?(?:grass)?(?: \w+)?|putting greens?|road ?sides?|roads?|streets?|yards?|arboret(?:um|a)|bioswales?|settlements?|village biome|^towns?$"),
    ("desert", r"(?:hyper[- ]?)?arid(?: \w+)?|(?:hot |cold |sonoran |mojave |chihuahuan |great basin )*deserts?(?: \w+)?|xeric|dry ?lands(?! (?:wheat|farm))|gobi"),
])

NEGATIVE = re.compile(r"\b(?:(?:negative|neg|extraction|pcr|kit|reagent|no[- ]template|process|lab(?:oratory)?|swab|field|plate|library|(?:pcr|sterile|nuclease[- ]free) water)[- ]?(?:\w+ ){0,2}(?:controls?|ctrl|blanks?|negatives?)"
                      r"|blanks?\d*|blank ?extraction|ntc\d*|(?:pcr|extraction) ?neg\w*|ultra ?pure water|control negatives?|(?:nuclease|rnase|dnase|dna)[- ]free water|dna extraction (?:reagents?|buffer|nc)|sterile (?:water|swab)(?: \w+)?|no[- ]template|exneg\w*|pcrneg\w*|negcon\w*|negctrl\w*)\b", re.I)
MOCK = re.compile(r"\b(?:mock(?:[- ]?(?:communit\w+|sample|dna|control|culture|\d+))?|zymo ?biomics.*|zymo mock|syn ?mock|pos(?:itive)?[- ]?(?:\w+ )?(?:controls?|ctrl)|(?:even|staggered) (?:mock|community)|spike[- ]?in control)\b(?![- ](?:inoc|infe|treat|trap|sham))", re.I)
# In run and sample names the words are often joined: TTNegativeControl1, MKCBLANK07, Extractblanktip2, 10_8NTC.
# Bare "neg", and NTC run into other letters, are left alone: they are also used for treatments and varieties.
JOINED_NEGATIVE = re.compile(r"neg(?:ative)?[ _.-]*(?:control|ctrl)|extract(?:ion)?[ _.-]*(?:blank|control)|blank(?!et)|pcr[ _.-]*neg|dna[ _.-]*free[ _.-]*water|(?-i:NTC(?=Nextera|\W*$))", re.I)
JOINED_MOCK = re.compile(r"pos(?:itive)?[ _.-]*(?:control|ctrl)|mock[ _.-]*com", re.I)
NOT_CONTROL = re.compile(r"mock[- ]?(?:inoc|infe|treat|sham)|zymo(?:biomics)? (?:\w+ ){0,3}(?:kit|extract)|negative p control|negative control \(fert|untreated|laboratory control strain|water control (?:plot|treat)|foliar|(?:microscopy|culture) negative|mock soil|inoculated|no fungal|inoculum|regular pcr control|pyrocosm|rediversif|samples and \w+ negative|^(?!.*\b(?:negative|blank)\b).*\bexperiment\w* controls?\b|\b(?:soils?|rhizospher\w*|roots?)\W{0,3}blank control|mock (?:endo|rhizo)|leaf discs|fermentation \d+ \w+ sample|fermentation \d+, \w+ sample|control day \d+ replicate|month blank replicate|control corals", re.I)

MISSING = re.compile(r"[\s\W\d]*(?:n/?\.?a\.?|nan|none|null|not[ _-]?(?:applicable|applicaple|collected|provided|available|determined|recorded|specified|measured|known|given|reported)\w*|not?[ _-]?(?:ap\w*|col\w*|relevant|involve\w*)|no host|host not involve\w*|unavailable|miss|mis+ing.*|missing.*|uncultured|unknown|un ?specified|undetermined|"
                     r"unidentified|restricted.*|other|various|tbd|metagenome|en?vironmental(?: samples?| source| material)?|environment(?: samples?)?|natural environment|misc\w*|sample|aliquot|yes|no|x|\d*)[\s\W]*", re.I)
BOILERPLATE = re.compile(r"(?:metagenome or environmental|mimarks (?:survey|specimen)(?: related)?|mims environmental/metagenome|microbe|invertebrate|plant|model organism or animal|generic|human|pathogen[^.]*?) sample from [\w .'-]*?(?:metagenome\b|$)|keywords: gsc:mixs?;?\s*(?:mi\w+(?::[\d.]+)?;?\s*)*"
                         r"|gsc:mixs?(?: \w+:[\d.]+)?|[a-z ]*\bgenome sequencing\b|this sample has been submitted by [^.]*\.?|illumina \w+ (?:paired end )?sequenc\w*(?:; )?", re.I)

# Archive "organism" labels that say what was sampled. Anything not here goes through the ordinary rules.
LABEL_MATERIAL = {
    "endophyte metagenome": "plant, part unstated", "root associated fungus metagenome": "root", "wood decay metagenome": "dead wood",
    "human metagenome": "animal, part unstated", "marine metagenome": None, "aquatic metagenome": None, "freshwater metagenome": None,
    "decomposition metagenome": None, "terrestrial metagenome": None, "estuary metagenome": None, "indoor metagenome": None,
    "hospital metagenome": None, "riverine metagenome": None, "pond metagenome": None, "watershed metagenome": None, "coral reef metagenome": None,
    "salt marsh metagenome": None, "wetland metagenome": None, "mangrove metagenome": None, "hot springs metagenome": None, "cave metagenome": None,
    "shoot metagenome": "stem or bark", "vaginal metagenome": "other body site", "fungus metagenome": None, "hydroponics metagenome": None,
    "ant fungus garden metagenome": "nest or hive", "dinoflagellate metagenome": None, "whole organism metagenome": None, "surface metagenome": "dust or surface",
    "indoor environment metagenome": None, "indoor metagenome;indoor environment metagenome": None, "food production metagenome": None, "egg metagenome": "other body site", "tobacco metagenome": "plant, part unstated",
    "painting metagenome": "dust or surface", "museum specimen metagenome": None, "sheep metagenome": "animal, part unstated", "invertebrate metagenome": "animal, part unstated", "fertilizer metagenome": "manure or compost",
}
LABEL_HABITAT = {"museum specimen metagenome": None, "terrestrial metagenome": None, "aquatic metagenome": None, "root metagenome": None}
LABEL_HOST = {  # the label names the host, so it is used only when no host is given
    "human": "Homo sapiens", "mouse": "Mus", "pig": "Sus scrofa", "bovine": "Bos taurus", "chicken": "Gallus gallus", "horse": "Equus caballus",
    "sheep": "Ovis aries", "feline": "Felis catus", "insect": "Insecta", "bee": "Apoidea", "bat": "Chiroptera", "bird": "Aves", "fish": "Actinopterygii",
    "amphibian": "Amphibia", "snake": "Serpentes", "tick": "Ixodida", "mosquito": "Culicidae", "beetle": "Coleoptera", "nematode": "Nematoda",
    "ant": "Formicidae", "coral": "Anthozoa", "mollusc": "Mollusca", "starfish": "Asteroidea", "spider": "Araneae", "frog": "Anura", "sponge": "Porifera",
}
# Names submitters use that a taxonomy search does not settle.
HOST_NAMES = {
    "db/db": "Mus musculus", "mice": "Mus musculus", "mouse": "Mus musculus", "human": "Homo sapiens", "humans": "Homo sapiens", "homo sapien": "Homo sapiens",
    "homo spaiens": "Homo sapiens", "patient": "Homo sapiens", "scn": "Heterodera glycines", "wheat": "Triticum aestivum", "winter wheat": "Triticum aestivum",
    "spring wheat": "Triticum aestivum", "durum wheat": "Triticum turgidum subsp. durum", "triticum turgidum l. var. durum": "Triticum turgidum subsp. durum",
    "canola": "Brassica napus", "corn": "Zea mays", "maize": "Zea mays", "zea maize": "Zea mays", "soybean": "Glycine max", "soy": "Glycine max", "gycine max": "Glycine max",
    "barley": "Hordeum vulgare", "rice": "Oryza sativa", "potato": "Solanum tuberosum", "tomato": "Solanum lycopersicum", "alfalfa": "Medicago sativa",
    "red clover": "Trifolium pratense", "switchgrass": "Panicum virgatum", "cotton": "Gossypium hirsutum", "onions": "Allium cepa", "onion": "Allium cepa",
    "carrots": "Daucus carota", "carrot": "Daucus carota", "apple": "Malus domestica", "honeycrisp": "Malus domestica", "grape": "Vitis vinifera", "grapevine": "Vitis vinifera",
    "sorghum": "Sorghum bicolor", "sunflower": "Helianthus annuus", "strawberry": "Fragaria x ananassa", "cranberry": "Vaccinium macrocarpon", "vaccninium macrocarpon": "Vaccinium macrocarpon",
    "poplar": "Populus", "aspen": "Populus tremuloides", "trembling aspen": "Populus tremuloides", "pine": "Pinus", "jack pine": "Pinus banksiana", "black spruce": "Picea mariana",
    "douglas fir": "Pseudotsuga menziesii", "douglas-fir": "Pseudotsuga menziesii", "oak": "Quercus", "maple": "Acer", "spruce": "Picea", "willow": "Salix", "citrus": "Citrus",
    "boxwood": "Buxus", "kochia": "Bassia scoparia", "olives": "Olea europaea", "ailanthus altissimus": "Ailanthus altissima", "cigar tobacco": "Nicotiana tabacum",
    "transgenic tobacco": "Nicotiana tabacum", "tobacco": "Nicotiana tabacum", "bermudagrass": "Cynodon dactylon", "turfgrass": "Poaceae", "grass": "Poaceae", "grasses": "Poaceae",
    "switchgrasses": "Panicum virgatum", "honey bee": "Apis mellifera", "honeybee": "Apis mellifera", "honey bee colony": "Apis mellifera", "bee": "Apoidea", "canine": "Canis lupus familiaris",
    "dog": "Canis lupus familiaris", "feline": "Felis catus", "cat": "Felis catus", "bovine": "Bos taurus", "cow": "Bos taurus", "cattle": "Bos taurus", "calf": "Bos taurus", "pig": "Sus scrofa",
    "swine": "Sus scrofa", "chicken": "Gallus gallus", "horse": "Equus caballus", "amargosa vole": "Microtus californicus scirpensis", "nematode": "Nematoda",
    "a. crepitans": "Acris crepitans", "l. catesbeianus": "Aquarana catesbeiana", "s. alterniflora": "Sporobolus alterniflorus", "c quinoa": "Chenopodium quinoa",
    "c album": "Chenopodium album", "c ficifolium": "Chenopodium ficifolium", "m. repens": "Maianthemum repens?", "antoilocapra americana": "Antilocapra americana",
    "plant": "Viridiplantae", "plantae": "Viridiplantae", "angiosperms": "Magnoliopsida", "prairie plants": "Viridiplantae", "native grasses": "Poaceae", "animal": "Metazoa",
    "banana": "Musa", "bananas": "Musa", "blueberry": "Vaccinium", "lettuce": "Lactuca sativa", "sugarcane": "Saccharum", "sugar cane": "Saccharum", "grapes": "Vitis vinifera", "rat": "Rattus norvegicus",
    "rats": "Rattus norvegicus", "c57bl/6": "Mus musculus", "c57bl/6j": "Mus musculus", "sheep": "Ovis aries", "tibetan sheep": "Ovis aries", "goat": "Capra hircus", "buffalo": "Bubalus bubalis",
    "yak": "Bos grunniens", "creeping bentgrass": "Agrostis stolonifera", "tea": "Camellia sinensis", "tea plant": "Camellia sinensis", "tea tree": "Camellia sinensis", "melon": "Cucumis melo",
    "watermelon": "Citrullus lanatus", "cucumber": "Cucumis sativus", "piglet": "Sus scrofa", "piglets": "Sus scrofa", "susscrofa domestica": "Sus scrofa", "sus scrofa domestica": "Sus scrofa", "beech": "Fagus",
    "walnut": "Juglans", "cherry": "Prunus", "broomcornmillet": "Panicum miliaceum", "foxtail millet": "Setaria italica", "peanut": "Arachis hypogaea", "oilseed rape": "Brassica napus", "rapeseed": "Brassica napus",
    "ginseng": "Panax ginseng", "cassava": "Manihot esculenta", "coffee": "Coffea", "cocoa": "Theobroma cacao", "cacao": "Theobroma cacao", "chinese cabbage": "Brassica rapa subsp. pekinensis", "konjac": "Amorphophallus konjac",
    "oat": "Avena sativa", "rye": "Secale cereale", "faba bean": "Vicia faba", "pea": "Pisum sativum", "eggplant": "Solanum melongena", "garlic": "Allium sativum", "kiwifruit": "Actinidia", "pear": "Pyrus",
    "peach": "Prunus persica", "mango": "Mangifera indica", "litchi": "Litchi chinensis", "rubber tree": "Hevea brasiliensis", "silkworm": "Bombyx mori", "giant panda": "Ailuropoda melanoleuca",
    "rabbit": "Oryctolagus cuniculus", "duck": "Anas platyrhynchos", "chinese fir": "Cunninghamia lanceolata", "moso bamboo": "Phyllostachys edulis", "masson pine": "Pinus massoniana", "sweet potato": "Ipomoea batatas",
    "sugar beet": "Beta vulgaris", "flax": "Linum usitatissimum", "hemp": "Cannabis sativa", "olive": "Olea europaea", "oil palm": "Elaeis guineensis", "plant sapiens": "Viridiplantae", "plants": "Viridiplantae", "trees": "Viridiplantae", "tree": "Viridiplantae",
}
HOST_NAMES.pop("m. repens")  # could be several species
