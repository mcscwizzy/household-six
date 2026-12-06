const UNITS = new Map();

function addUnit(dimension, system, baseFactor, displayUnit, aliases) {
  const entry = { dimension, system, baseFactor, displayUnit };
  for (const alias of aliases) UNITS.set(alias, entry);
}

addUnit('volume', 'us', 4.92892159375, 'tsp', ['tsp', 'teaspoon', 'teaspoons']);
addUnit('volume', 'us', 14.78676478125, 'tbsp', ['tbsp', 'tablespoon', 'tablespoons']);
addUnit('volume', 'us', 29.5735295625, 'fl oz', ['fl oz', 'fluid ounce', 'fluid ounces']);
addUnit('volume', 'us', 236.5882365, 'cup', ['c', 'cup', 'cups']);
addUnit('volume', 'metric', 1, 'ml', ['ml', 'milliliter', 'milliliters', 'millilitre', 'millilitres']);
addUnit('volume', 'metric', 1000, 'l', ['l', 'liter', 'liters', 'litre', 'litres']);

addUnit('mass', 'us', 28.349523125, 'oz', ['oz', 'ounce', 'ounces']);
addUnit('mass', 'us', 453.59237, 'lb', ['lb', 'lbs', 'pound', 'pounds']);
addUnit('mass', 'metric', 1, 'g', ['g', 'gram', 'grams']);
addUnit('mass', 'metric', 1000, 'kg', ['kg', 'kilogram', 'kilograms']);

function numberText(value, digits) {
  if (!Number.isFinite(value)) return String(value);
  return value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

function convertedUnit(entry, quantity, targetSystem) {
  const base = quantity * entry.baseFactor;
  if (entry.dimension === 'volume' && targetSystem === 'metric') {
    return base >= 1000 ? { quantity: base / 1000, unit: 'L' } : { quantity: base, unit: 'ml' };
  }
  if (entry.dimension === 'mass' && targetSystem === 'metric') {
    return base >= 1000 ? { quantity: base / 1000, unit: 'kg' } : { quantity: base, unit: 'g' };
  }
  if (entry.dimension === 'volume') {
    const cups = base / 236.5882365;
    if (cups >= 0.25) return { quantity: cups, unit: Math.abs(cups - 1) < 0.005 ? 'cup' : 'cups' };
    const tablespoons = base / 14.78676478125;
    if (tablespoons >= 0.25) return { quantity: tablespoons, unit: 'tbsp' };
    return { quantity: base / 4.92892159375, unit: 'tsp' };
  }
  const ounces = base / 28.349523125;
  if (ounces >= 16) return { quantity: ounces / 16, unit: 'lb' };
  return { quantity: ounces, unit: 'oz' };
}

/** Format a scaled ingredient, converting only units with a fixed known ratio. */
export function formatRecipeIngredient(quantity, unit, requestedServings, baseServings, targetSystem = 'saved') {
  const originalUnit = typeof unit === 'string' ? unit : '';
  if (quantity === null || quantity === undefined
      || typeof quantity === 'string' && !quantity.trim()) return originalUnit;
  const amount = Number(quantity);
  const wanted = Number(requestedServings);
  const base = Number(baseServings);
  if (!Number.isFinite(amount) || !Number.isFinite(wanted) || wanted <= 0
      || !Number.isFinite(base) || base <= 0) {
    return `${quantity}${originalUnit ? ` ${originalUnit}` : ''}`;
  }

  const scaled = amount * wanted / base;
  const key = originalUnit.trim().toLocaleLowerCase().replace(/\s+/g, ' ');
  const entry = UNITS.get(key);
  if (!entry || !['us', 'metric'].includes(targetSystem) || entry.system === targetSystem) {
    return `${numberText(scaled, 4)}${originalUnit ? ` ${originalUnit}` : ''}`;
  }

  const result = convertedUnit(entry, scaled, targetSystem);
  return `${numberText(result.quantity, 2)} ${result.unit}`;
}
