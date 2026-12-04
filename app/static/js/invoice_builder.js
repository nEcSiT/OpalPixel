/**
 * OpalPixel Invoice Builder & Customer Picker module.
 * Shared by create_invoice.html and edit_invoice.html.
 * All totals are computed in integer minor units (pesewas) matching the server.
 */
(function () {
  function toMinor(val) {
    const cleaned = String(val ?? '').replace(/,/g, '').trim();
    if (!cleaned) return 0;
    const num = parseFloat(cleaned);
    if (!Number.isFinite(num) || num < 0) return 0;
    return Math.round(num * 100);
  }

  function fmtCurrency(minor, symbol) {
    const sym = symbol || window.OPAL_CURRENCY || 'GH₵';
    return sym + ' ' + (minor / 100).toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('invoiceForm');
    if (!form) return;

    const currency = form.dataset.currency || 'GH₵';
    window.OPAL_CURRENCY = currency;

    // -- Line items & live preview ----------------------------------------
    const body = document.getElementById('lineItemsBody');
    const addRowBtn = document.getElementById('addRow');
    const previewItems = document.getElementById('previewItems');
    const previewClient = document.getElementById('previewClient');
    const previewEmail = document.getElementById('previewEmail');
    const previewPhone = document.getElementById('previewPhone');
    const previewAddress = document.getElementById('previewAddress');
    const previewDueDate = document.getElementById('previewDueDate');
    const previewIssueDate = document.getElementById('previewIssueDate');
    const previewSubtotal = document.getElementById('previewSubtotal');
    const previewDiscountRow = document.getElementById('previewDiscountRow');
    const previewDiscountAmount = document.getElementById('previewDiscountAmount');
    const previewTotal = document.getElementById('previewTotal');
    const previewGrandTotal = document.getElementById('previewGrandTotal');
    const previewTaxLabel = document.getElementById('previewTaxLabel');
    const previewTaxAmount = document.getElementById('previewTaxAmount');
    const previewPlanRows = document.getElementById('previewPlanRows');
    const previewDepositLabel = document.getElementById('previewDepositLabel');
    const previewDepositAmount = document.getElementById('previewDepositAmount');
    const previewBalanceAmount = document.getElementById('previewBalanceAmount');
    const dueDateInput = form.querySelector('input[name="due_date"]');
    const taxRateInput = form.querySelector('input[name="tax_rate"]');
    const discountInput = form.querySelector('input[name="discount"]');
    const customPctInput = form.querySelector('input[name="custom_deposit_pct"]');
    const planInputs = form.querySelectorAll('input[name="payment_plan"]');
    const mobileTotalBar = document.getElementById('mobileTotalAmount');

    if (previewIssueDate && !previewIssueDate.dataset.locked) {
      const today = new Date();
      previewIssueDate.textContent = today.toLocaleDateString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
      });
    }

    function getDepositPct() {
      const checked = form.querySelector('input[name="payment_plan"]:checked');
      const val = checked ? checked.value : '70/30';
      if (val === 'full') return 100;
      if (val === 'custom') {
        const p = parseInt(customPctInput?.value || '50', 10);
        return Number.isFinite(p) ? Math.max(1, Math.min(99, p)) : 50;
      }
      return 70;
    }

    function updateRowTotal(row) {
      const qty = Math.max(0, parseFloat(row.querySelector('input[name="quantities[]"]')?.value || '0') || 0);
      const priceMinor = toMinor(row.querySelector('input[name="prices[]"]')?.value || '0');
      const lineMinor = Math.round(qty * priceMinor);
      const cell = row.querySelector('.line-total');
      if (cell) cell.textContent = fmtCurrency(lineMinor, currency);
    }

    function rebuildPreview() {
      if (!body) return;
      const rows = Array.from(body.children);
      let subtotalMinor = 0;

      if (previewItems) previewItems.innerHTML = '';

      rows.forEach((row) => {
        const desc = (row.querySelector('input[name="descriptions[]"]')?.value || '').trim() || '—';
        const qty = Math.max(0, parseFloat(row.querySelector('input[name="quantities[]"]')?.value || '0') || 0);
        const priceMinor = toMinor(row.querySelector('input[name="prices[]"]')?.value || '0');
        const lineMinor = Math.round(qty * priceMinor);
        subtotalMinor += lineMinor;

        if (previewItems) {
          const tr = document.createElement('tr');
          const tdDesc = document.createElement('td');
          tdDesc.className = 'py-3 font-semibold text-ink-900';
          tdDesc.textContent = desc;
          const tdQty = document.createElement('td');
          tdQty.className = 'py-3 text-center tabular-nums';
          tdQty.textContent = qty ? String(qty) : '—';
          const tdPrice = document.createElement('td');
          tdPrice.className = 'py-3 text-right tabular-nums';
          tdPrice.textContent = fmtCurrency(priceMinor, currency);
          const tdTot = document.createElement('td');
          tdTot.className = 'py-3 text-right font-bold tabular-nums';
          tdTot.textContent = fmtCurrency(lineMinor, currency);
          tr.append(tdDesc, tdQty, tdPrice, tdTot);
          previewItems.appendChild(tr);
        }
      });

      const discountMinor = Math.min(subtotalMinor, toMinor(discountInput?.value || '0'));
      const taxableMinor = Math.max(0, subtotalMinor - discountMinor);
      const taxRate = Math.max(0, parseFloat(taxRateInput?.value || '0') || 0);
      const taxMinor = Math.round(taxableMinor * (taxRate / 100));
      const grandMinor = taxableMinor + taxMinor;

      if (previewSubtotal) previewSubtotal.textContent = fmtCurrency(subtotalMinor, currency);
      if (previewDiscountRow) previewDiscountRow.classList.toggle('hidden', discountMinor <= 0);
      if (previewDiscountAmount) previewDiscountAmount.textContent = '-' + fmtCurrency(discountMinor, currency);
      if (previewTaxLabel) previewTaxLabel.textContent = `Tax (${taxRate.toFixed(1)}%)`;
      if (previewTaxAmount) previewTaxAmount.textContent = fmtCurrency(taxMinor, currency);
      if (previewTotal) previewTotal.textContent = fmtCurrency(grandMinor, currency);
      if (previewGrandTotal) previewGrandTotal.textContent = fmtCurrency(grandMinor, currency);
      if (mobileTotalBar) mobileTotalBar.textContent = fmtCurrency(grandMinor, currency);

      const depPct = getDepositPct();
      if (previewPlanRows) {
        previewPlanRows.classList.toggle('hidden', depPct >= 100);
        const depMinor = Math.round(grandMinor * (depPct / 100));
        const balMinor = Math.max(0, grandMinor - depMinor);
        if (previewDepositLabel) previewDepositLabel.textContent = `Deposit (${depPct}%)`;
        if (previewDepositAmount) previewDepositAmount.textContent = fmtCurrency(depMinor, currency);
        if (previewBalanceAmount) previewBalanceAmount.textContent = fmtCurrency(balMinor, currency);
      }
    }

    function wireRow(row) {
      const descInput = row.querySelector('input[name="descriptions[]"]');
      const qtyInput = row.querySelector('input[name="quantities[]"]');
      const priceInput = row.querySelector('input[name="prices[]"]');
      const removeBtn = row.querySelector('.remove-row');

      [descInput, qtyInput, priceInput].forEach((input) => {
        if (input) {
          input.addEventListener('input', () => {
            updateRowTotal(row);
            rebuildPreview();
          });
        }
      });

      if (removeBtn) {
        removeBtn.addEventListener('click', () => {
          if (body.children.length > 1) {
            row.remove();
            rebuildPreview();
          }
        });
      }

      updateRowTotal(row);
    }

    function addLineItemRow(desc = '', qty = 1, price = '0.00') {
      if (!body || !body.firstElementChild) return;
      const row = body.firstElementChild.cloneNode(true);
      row.querySelector('input[name="descriptions[]"]').value = desc;
      row.querySelector('input[name="quantities[]"]').value = qty;
      row.querySelector('input[name="prices[]"]').value = typeof price === 'number' ? price.toFixed(2) : price;
      wireRow(row);
      body.appendChild(row);
      rebuildPreview();
      return row;
    }

    if (body) {
      Array.from(body.children).forEach(wireRow);
      if (addRowBtn) {
        addRowBtn.addEventListener('click', () => {
          const r = addLineItemRow('', 1, '0.00');
          r?.querySelector('input[name="descriptions[]"]')?.focus();
        });
      }
      const catalogSelect = document.getElementById('catalogPickerSelect');
      if (catalogSelect) {
        catalogSelect.addEventListener('change', () => {
          const opt = catalogSelect.selectedOptions[0];
          if (!opt || !opt.value) return;
          const desc = opt.dataset.desc || '';
          const price = opt.dataset.price || '0.00';
          const firstRow = body.firstElementChild;
          const firstDesc = firstRow?.querySelector('input[name="descriptions[]"]');
          if (body.children.length === 1 && firstDesc && !firstDesc.value.trim()) {
            firstDesc.value = desc;
            firstRow.querySelector('input[name="quantities[]"]').value = '1';
            firstRow.querySelector('input[name="prices[]"]').value = price;
            updateRowTotal(firstRow);
            rebuildPreview();
          } else {
            addLineItemRow(desc, 1, price);
          }
          catalogSelect.value = '';
        });
      }
    }

    [dueDateInput, taxRateInput, discountInput, customPctInput].forEach((el) => {
      if (el) {
        el.addEventListener('input', () => {
          if (dueDateInput && previewDueDate) {
            previewDueDate.textContent = dueDateInput.value
              ? `Due by ${dueDateInput.value}`
              : 'Upon payment / Issue receipt';
          }
          rebuildPreview();
        });
      }
    });

    planInputs.forEach((radio) => {
      radio.addEventListener('change', () => {
        if (customPctInput) {
          customPctInput.classList.toggle('hidden', radio.value !== 'custom' || !radio.checked);
        }
        rebuildPreview();
      });
    });

    // -- Customer Picker ---------------------------------------------------
    const pickerRoot = document.querySelector('[data-customer-picker]');
    const customerIdInput = document.getElementById('customerIdInput');
    const searchBoxWrap = document.getElementById('customerSearchBox');
    const searchInput = document.getElementById('customerSearchInput');
    const resultsPanel = document.getElementById('customerPickerResults');
    const selectedCard = document.getElementById('selectedCustomerCard');
    const repeatBtn = document.getElementById('repeatLastItemsBtn');

    let activeIdx = -1;

    function closeResults() {
      if (resultsPanel) resultsPanel.classList.add('hidden');
      activeIdx = -1;
    }

    function openResults() {
      if (resultsPanel && resultsPanel.innerHTML.trim()) {
        resultsPanel.classList.remove('hidden');
      }
    }

    function updatePreviewCustomer(c) {
      if (previewClient) previewClient.textContent = c.display_name || 'Select a customer';
      if (previewEmail) previewEmail.textContent = c.email || '—';
      if (previewPhone) previewPhone.textContent = c.phone || '—';
      if (previewAddress) previewAddress.textContent = c.address || '—';
    }

    function applyCustomerToCard(c, applyDefaults) {
      if (!customerIdInput || !selectedCard) return;
      customerIdInput.value = c.id;

      const elName = document.getElementById('cardCustName');
      const elNum = document.getElementById('cardCustNumber');
      const elContact = document.getElementById('cardCustContact');
      const elAddr = document.getElementById('cardCustAddress');
      const elMeta = document.getElementById('cardCustMeta');
      const elDefaultsHint = document.getElementById('cardCustDefaults');
      const editBtn = document.getElementById('cardEditCustomerBtn');

      if (elName) {
        elName.textContent = c.display_name || '';
        elName.href = `/customers/${c.id}`;
      }
      if (elNum) elNum.textContent = c.customer_number || '';
      if (elContact) {
        const parts = [c.email, c.phone].filter(Boolean);
        elContact.textContent = parts.join(' · ') || 'No contact info';
      }
      if (elAddr) {
        const addrParts = [c.address, c.tin ? `TIN: ${c.tin}` : ''].filter(Boolean);
        elAddr.textContent = addrParts.join(' · ');
      }
      if (elMeta) {
        const metaParts = [];
        if (c.last_invoice_date) metaParts.push(`Last invoice ${c.last_invoice_date}`);
        if (typeof c.open_count === 'number') metaParts.push(`${c.open_count} open`);
        elMeta.textContent = metaParts.join(' · ');
      }
      if (editBtn) editBtn.dataset.customerId = c.id;

      if (applyDefaults) {
        const applied = [];
        if (c.default_tax_rate_bp !== null && c.default_tax_rate_bp !== undefined && c.default_tax_rate_bp !== '' && taxRateInput) {
          const pct = (Number(c.default_tax_rate_bp) / 100).toFixed(2);
          taxRateInput.value = pct;
          applied.push(`Tax ${pct}%`);
        }
        if (c.default_due_in_days !== null && c.default_due_in_days !== undefined && c.default_due_in_days !== '' && dueDateInput) {
          const dt = new Date();
          dt.setDate(dt.getDate() + Number(c.default_due_in_days));
          dueDateInput.value = dt.toISOString().slice(0, 10);
          applied.push(`Due +${c.default_due_in_days}d`);
        }
        if (c.default_payment_plan) {
          const plan = c.default_payment_plan;
          planInputs.forEach((r) => {
            if (plan.startsWith('custom:') && r.value === 'custom') {
              r.checked = true;
              if (customPctInput) {
                customPctInput.value = plan.split(':')[1] || '50';
                customPctInput.classList.remove('hidden');
              }
            } else if (r.value === plan) {
              r.checked = true;
              if (customPctInput) customPctInput.classList.add('hidden');
            }
          });
          applied.push(`Plan ${plan}`);
        }
        if (elDefaultsHint) {
          elDefaultsHint.textContent = applied.length ? `Defaults applied: ${applied.join(' · ')}` : '';
          elDefaultsHint.classList.toggle('hidden', !applied.length);
        }
      }

      selectedCard.classList.remove('hidden');
      if (searchBoxWrap) searchBoxWrap.classList.add('hidden');
      closeResults();
      updatePreviewCustomer(c);
      rebuildPreview();

      if (repeatBtn) {
        fetch(`/customers/${c.id}/last-items`)
          .then((r) => r.json())
          .then((data) => {
            const hasItems = Array.isArray(data.items) && data.items.length > 0;
            repeatBtn.classList.toggle('hidden', !hasItems);
            repeatBtn.dataset.customerId = c.id;
            repeatBtn.dataset.invoiceNumber = data.invoice_number || '';
          })
          .catch(() => repeatBtn.classList.add('hidden'));
      }
    }

    window.opalPicker = {
      selectFromElement(el) {
        const cid = el.dataset.customerId;
        const quick = {
          id: cid,
          customer_number: el.dataset.customerNumber || '',
          display_name: el.dataset.displayName || '',
          email: el.dataset.email || '',
          phone: el.dataset.phone || '',
          address: el.dataset.address || '',
          tin: el.dataset.tin || '',
          default_tax_rate_bp: el.dataset.defaultTaxBp !== '' ? Number(el.dataset.defaultTaxBp) : null,
          default_payment_plan: el.dataset.defaultPlan || '',
          default_due_in_days: el.dataset.defaultDueDays !== '' ? Number(el.dataset.defaultDueDays) : null,
        };
        applyCustomerToCard(quick, true);
        fetch(`/customers/${cid}/info`)
          .then((r) => (r.ok ? r.json() : null))
          .then((info) => {
            if (info && info.id) applyCustomerToCard(info, false);
          })
          .catch(() => {});
      },

      useExisting(cid) {
        fetch(`/customers/${cid}/info`)
          .then((r) => (r.ok ? r.json() : null))
          .then((info) => {
            if (info && info.id) {
              applyCustomerToCard(info, true);
              window.closeCustomerDrawer && window.closeCustomerDrawer();
            }
          });
        return true;
      },

      clearSelection() {
        if (customerIdInput) customerIdInput.value = '';
        if (selectedCard) selectedCard.classList.add('hidden');
        if (searchBoxWrap) searchBoxWrap.classList.remove('hidden');
        if (repeatBtn) repeatBtn.classList.add('hidden');
        if (searchInput) {
          searchInput.value = '';
          searchInput.focus();
        }
        updatePreviewCustomer({});
      },

      openCreateDrawer(prefill) {
        closeResults();
        const url = `/customers/new?picker=1&name=${encodeURIComponent(prefill || '')}`;
        window.openCustomerDrawer(url);
      },

      openEditDrawer(cid) {
        if (!cid) return;
        const url = `/customers/${encodeURIComponent(cid)}/edit?picker=1`;
        window.openCustomerDrawer(url);
      },

      async submitDrawerForm(event, drawerForm) {
        event.preventDefault();
        const errBox = document.getElementById('drawerFormError');
        if (errBox) errBox.classList.add('hidden');
        const sep = drawerForm.action.includes('?') ? '&' : '?';
        try {
          const resp = await fetch(`${drawerForm.action}${sep}format=json`, {
            method: 'POST',
            body: new FormData(drawerForm),
          });
          const data = await resp.json();
          if (!resp.ok) {
            if (errBox) {
              errBox.textContent = data.error || 'Could not save customer.';
              errBox.classList.remove('hidden');
            }
            return false;
          }
          applyCustomerToCard(data, true);
          window.closeCustomerDrawer();
        } catch (err) {
          if (errBox) {
            errBox.textContent = 'Network error saving customer.';
            errBox.classList.remove('hidden');
          }
        }
        return false;
      },
    };

    window.openCustomerDrawer = function (url) {
      const container = document.getElementById('customerDrawerContainer');
      if (!container) return;
      if (window.htmx) {
        htmx.ajax('GET', url, '#customerDrawerContainer');
      } else {
        fetch(url)
          .then((r) => r.text())
          .then((html) => {
            container.innerHTML = html;
          });
      }
    };

    window.closeCustomerDrawer = function () {
      const container = document.getElementById('customerDrawerContainer');
      if (container) container.innerHTML = '';
    };

    if (searchInput && resultsPanel) {
      document.body.addEventListener('htmx:afterSwap', (evt) => {
        if (evt.detail.target === resultsPanel) {
          activeIdx = -1;
          openResults();
        }
      });

      searchInput.addEventListener('focus', () => {
        if (!resultsPanel.innerHTML.trim() && window.htmx) {
          htmx.ajax('GET', `/customers/search?q=${encodeURIComponent(searchInput.value)}&limit=8`, '#customerPickerResults');
        } else {
          openResults();
        }
      });

      searchInput.addEventListener('keydown', (e) => {
        const items = Array.from(resultsPanel.querySelectorAll('[data-picker-item]'));
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          openResults();
          if (!items.length) return;
          activeIdx = (activeIdx + 1) % items.length;
          items.forEach((el, i) => el.classList.toggle('bg-opal-100/80', i === activeIdx));
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (!items.length) return;
          activeIdx = (activeIdx - 1 + items.length) % items.length;
          items.forEach((el, i) => el.classList.toggle('bg-opal-100/80', i === activeIdx));
        } else if (e.key === 'Enter' && !resultsPanel.classList.contains('hidden')) {
          if (items.length) {
            e.preventDefault();
            const chosen = items[activeIdx >= 0 ? activeIdx : 0];
            chosen.click();
          }
        } else if (e.key === 'Escape') {
          closeResults();
        }
      });

      document.addEventListener('click', (e) => {
        if (pickerRoot && !pickerRoot.contains(e.target)) {
          closeResults();
        }
      });
    }

    if (repeatBtn) {
      repeatBtn.addEventListener('click', () => {
        const cid = repeatBtn.dataset.customerId || customerIdInput?.value;
        if (!cid || !body) return;
        fetch(`/customers/${cid}/last-items`)
          .then((r) => r.json())
          .then((data) => {
            if (!Array.isArray(data.items) || !data.items.length) return;
            while (body.children.length > 1) {
              body.lastElementChild.remove();
            }
            data.items.forEach((item, idx) => {
              if (idx === 0) {
                const first = body.firstElementChild;
                first.querySelector('input[name="descriptions[]"]').value = item.description || '';
                first.querySelector('input[name="quantities[]"]').value = item.quantity || 1;
                first.querySelector('input[name="prices[]"]').value = Number(item.unit_price || 0).toFixed(2);
                updateRowTotal(first);
              } else {
                addLineItemRow(item.description || '', item.quantity || 1, Number(item.unit_price || 0));
              }
            });
            rebuildPreview();
          });
      });
    }

    rebuildPreview();
  });
})();
