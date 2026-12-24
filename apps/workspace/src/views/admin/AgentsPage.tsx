"use client";

import { useState } from "react";
import { useNavigation } from "@opal/navigation";
import { SvgNortPoleOctagon, SvgPlus, SvgTag } from "@opal/icons";
import { Button } from "@opal/components";
import { SettingsLayouts } from "@opal/layouts";
import { useTranslations } from "next-intl";

import { hasPermission } from "@/lib/permissions/utils";
import { Permission } from "@/lib/types";
import { useUser } from "@/providers/UserProvider";
import AgentsTable from "./AgentsPage/AgentsTable";
import { CategoriesModal } from "./AgentsPage/CategoriesModal";

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function AgentsPage() {
  const t = useTranslations("admin.agents");
  const navigation = useNavigation();
  const { permissions } = useUser();
  const [editingCategories, setEditingCategories] = useState(false);
  const canEditCategories = hasPermission(
    permissions,
    Permission.FULL_ADMIN_PANEL_ACCESS
  );

  return (
    <SettingsLayouts.Root>
      {editingCategories && (
        <CategoriesModal onClose={() => setEditingCategories(false)} />
      )}
      <SettingsLayouts.Header
        title={t("header.title")}
        description={t("header.description")}
        icon={SvgNortPoleOctagon}
        stackActionsOnMobile
        actions={[
          canEditCategories && (
            <Button
              key="categories"
              prominence="secondary"
              icon={SvgTag}
              onClick={() => setEditingCategories(true)}
            >
              {t("categories.button")}
            </Button>
          ),
          <Button
            key="primary"
            {...navigation.linkTo("/app/agents/create?admin=true")}
            icon={SvgPlus}
          >
            {t("newAgentButton.label")}
          </Button>,
        ]}
      />
      <SettingsLayouts.Body>
        <AgentsTable />
      </SettingsLayouts.Body>
    </SettingsLayouts.Root>
  );
}
