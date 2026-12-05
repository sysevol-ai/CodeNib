// A choice among a list, drawn by the window itself rather than a native
// <select>, whose menu did not open in the app's WKWebView dialogs. It
// filters as you type, which a list of thirty SSH hosts needs anyway.

import { Check, ChevronsUpDown } from "lucide-react";
import { useState } from "react";
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

export interface PickerOption {
  value: string;
  label: string;
}

export function Picker({
  id,
  value,
  onChange,
  options,
  placeholder,
  search,
  empty = "Nothing matches.",
  disabled,
}: {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  options: PickerOption[];
  placeholder: string;
  /** Placeholder of the filter box; without it the list has none. */
  search?: string;
  empty?: string;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const chosen = options.find((o) => o.value === value);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild disabled={disabled}>
        <button
          id={id}
          type="button"
          role="combobox"
          aria-expanded={open}
          className="add-select picker-trigger"
          data-empty={chosen ? undefined : "yes"}
        >
          <span className="picker-value">{chosen ? chosen.label : placeholder}</span>
          <ChevronsUpDown className="picker-chevron" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent className="picker-menu" align="start">
        <Command>
          {search && <CommandInput placeholder={search} />}
          <CommandList>
            <CommandEmpty>{empty}</CommandEmpty>
            {options.map((o) => (
              <CommandItem
                key={o.value}
                value={o.label}
                onSelect={() => {
                  onChange(o.value);
                  setOpen(false);
                }}
              >
                <Check className="picker-check" data-on={o.value === value ? "yes" : "no"} aria-hidden />
                <span className="picker-label">{o.label}</span>
              </CommandItem>
            ))}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
